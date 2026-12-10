"""Projection locale des jobs, sans admission ni effet distant."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hmac
from http import HTTPStatus
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import stat
import struct
from threading import Event, Thread
import time
from urllib.parse import parse_qsl

from gitlab_checkout import open_private_directory
from gitlab_queue import DB_NAME, SQLiteQueue
from gitlab_runtime import RunCode


SOCKET_NAME = "jobs.sock"
_LOG = logging.getLogger(__name__)
HEAD_LIMIT = 8192
IO_SECONDS = 0.5
QUERY_SECONDS = 0.1
GROUPS = {
    "waiting": ("pending", "result_ready"),
    "running": ("running",),
    "finished": ("prepared", "failed", "interrupted", "obsolete"),
}
STATES = {status: group for group, statuses in GROUPS.items() for status in statuses}
RESULT_CODES = {code.value for code in RunCode}
REPORT_STATUSES = {"complete", "partial", "refused"}
EXPORT_STATES = {"prepared": "acknowledged", "result_ready": "awaiting_export"}
HEAD_FIELD = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[\t\x20-\x7e]*")
JOB_ID = r"[a-f0-9]{64}"


class RequestError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


def _bad_request():
    return RequestError(400, "invalid_request")


def _positive(value, maximum=2**63 - 1):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) > maximum:
        raise _bad_request()
    return int(value)


def _filters(query, projects):
    try:
        pairs = parse_qsl(query, strict_parsing=True, keep_blank_values=True,
                          max_num_fields=6, errors="strict")
    except ValueError:
        raise _bad_request() from None
    params = dict(pairs)
    if len(params) != len(pairs) or params.keys() - {
            "project_id", "kind", "iid", "state", "limit", "cursor"}:
        raise _bad_request()
    project = _positive(params["project_id"]) if "project_id" in params else None
    kind = params.get("kind")
    iid = _positive(params["iid"]) if "iid" in params else None
    state = params.get("state")
    limit = _positive(params.get("limit", "50"), 100)
    if ((kind is not None and kind not in ("issue", "mr"))
            or (state is not None and state not in GROUPS)
            or (iid is not None and (project is None or kind is None))):
        raise _bad_request()
    if project is not None and project not in projects:
        raise RequestError(404, "not_found")
    return (project, kind, iid, state), limit, params.get("cursor")


def _cursor(secret, scope, last_job_id):
    proof = hmac.digest(secret, repr((scope, last_job_id)).encode(), "sha256").hex()
    return f"{last_job_id}.{proof}"


def _before(secret, scope, cursor):
    if cursor is None:
        return None
    if not re.fullmatch(JOB_ID + r"\.[a-f0-9]{64}", cursor):
        raise _bad_request()
    last_job_id = cursor.split(".", 1)[0]
    if not hmac.compare_digest(cursor, _cursor(secret, scope, last_job_id)):
        raise _bad_request()
    return last_job_id


def _select(db, instance, projects, *, filters=(None, None, None, None),
            before=None, job_id=None, limit=1):
    clauses = ["c.instance = ?", "c.project IN (" + ",".join("?" for _ in projects) + ")"]
    args = [instance, *projects]
    project, kind, iid, state = filters
    for column, value in (("c.project", project), ("c.iid", iid),
                          ("c.kind", "mr_main" if kind == "mr" else kind),
                          ("j.id", job_id)):
        if value is not None:
            clauses.append(column + " = ?")
            args.append(value)
    if state is not None:
        statuses = GROUPS[state]
        clauses.append("j.status IN (" + ",".join("?" for _ in statuses) + ")")
        args.extend(statuses)
    if before is not None:
        clauses.append("j.seq < (SELECT seq FROM jobs WHERE id = ?)")
        args.append(before)
    # Le LIMIT est appliqué avant les lectures de métadonnées des JSON.
    query = """WITH page AS MATERIALIZED (
        SELECT j.seq, j.id, j.action, j.status, j.result_json, j.snapshot,
               c.id AS conversation, c.project, c.kind, c.iid
        FROM jobs j JOIN conversations c ON c.id = j.conversation
        WHERE """ + " AND ".join(clauses) + """ ORDER BY j.seq DESC LIMIT ?
        )
        SELECT p.id, p.action, p.status, p.project, p.kind, p.iid,
               CASE WHEN p.kind = 'mr_main' THEN json_extract(m.body, '$.refs[2]') END,
               json_extract(p.result_json, '$.code'),
               json_extract(p.result_json, '$.report.status'), m.seq
        FROM page p LEFT JOIN snapshots s ON (s.conversation, s.digest) = (p.conversation, p.snapshot)
        LEFT JOIN messages m ON m.seq = s.message AND m.conversation = p.conversation
        ORDER BY p.seq DESC"""
    with closing(db.execute(query, (*args, limit))) as cursor:
        return cursor.fetchall()


def _job(row):
    job_id, action, status, project, kind, iid, sha, reason, coverage, snapshot_id = row
    if (snapshot_id is None or not isinstance(job_id, str) or not re.fullmatch(JOB_ID, job_id)
            or status not in STATES or action not in ("analyze", "audit", "reply")
            or kind not in ("issue", "mr_main") or type(project) is not int or project <= 0
            or type(iid) is not int or iid <= 0
            or (kind == "mr_main" and
                (not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha)))):
        raise RequestError(503, "state_unavailable")
    return {
        "id": job_id, "action": action, "status": status, "state": STATES[status],
        "target": {"project_id": project, "kind": "mr" if kind == "mr_main" else "issue", "iid": iid},
        "target_sha": sha,
        "result_code": reason if isinstance(reason, str) and reason in RESULT_CODES else None,
        "reported_status": coverage if isinstance(coverage, str) and coverage in REPORT_STATUSES else None,
        "export_status": EXPORT_STATES.get(status, "not_confirmed"),
    }


class JobReader:
    """Lit des pages bornées, même pendant le travail réseau de l'écrivain."""
    def __init__(self, store, db):
        self.db = db
        self.gate = store.read_gate
        self.instance = store.instance
        self.secret = secrets.token_bytes(32)

    def read(self, uid, projects, path, query):
        if path == "/v1/jobs":
            filters, limit, cursor = _filters(query, projects)
            scope = (uid, projects, filters)
            selection = dict(filters=filters, before=_before(self.secret, scope, cursor), limit=limit + 1)
        elif match := re.fullmatch(r"/v1/jobs/(" + JOB_ID + ")", path):
            if query:
                raise _bad_request()
            selection = dict(job_id=match[1])
        else:
            raise RequestError(404, "not_found")

        deadline = time.monotonic() + QUERY_SECONDS
        if not self.gate.acquire(timeout=QUERY_SECONDS):
            raise RequestError(503, "state_unavailable")
        try:
            self.db.set_progress_handler(lambda: time.monotonic() >= deadline, 500)
            rows = _select(self.db, self.instance, projects, **selection)
        except sqlite3.Error:
            raise RequestError(503, "state_unavailable") from None
        finally:
            self.db.set_progress_handler(None, 0)
            self.gate.release()

        observed = datetime.now(timezone.utc).isoformat()
        if path != "/v1/jobs":
            if not rows:
                raise RequestError(404, "not_found")
            return {"job": _job(rows[0]), "observed_at": observed}
        jobs = [_job(row) for row in rows[:limit]]
        next_cursor = _cursor(self.secret, scope, jobs[-1]["id"]) if len(rows) > limit else None
        return {"jobs": jobs, "next_cursor": next_cursor, "observed_at": observed}


def _request(client):
    deadline = time.monotonic() + IO_SECONDS
    head = b""
    while b"\r\n\r\n" not in head and len(head) < HEAD_LIMIT:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        client.settimeout(remaining)
        data = client.recv(min(4096, HEAD_LIMIT - len(head)))
        if not data:
            raise _bad_request()
        head += data
    raw, sep, extra = head.partition(b"\r\n\r\n")
    if not sep:
        raise RequestError(431, "headers_too_large")
    start, *fields = raw.split(b"\r\n")
    match = re.fullmatch(rb"([A-Z]+) (/[\x21-\x7e]*) HTTP/1\.[01]", start)
    if not match or extra or any(not HEAD_FIELD.fullmatch(field) for field in fields):
        raise _bad_request()
    headers = {}
    for field in fields:
        name, value = field.split(b":", 1)
        name = name.lower()
        if name in headers:
            raise _bad_request()
        headers[name] = value.strip()
    if b"transfer-encoding" in headers or headers.get(b"content-length", b"0") != b"0":
        raise _bad_request()
    if match[1] != b"GET":
        raise RequestError(405, "method_not_allowed")
    target = match[2].decode("ascii")
    if target.startswith("//") or "#" in target:
        raise _bad_request()
    return target.partition("?")[::2]


def _serve_client(client, reader, readers):
    with client:
        try:
            _, uid, _ = struct.unpack("iII", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            try:
                target = _request(client)
            except RequestError:
                if uid not in readers:
                    raise RequestError(403, "access_denied") from None
                raise
            projects = readers.get(uid)
            if projects is None:
                raise RequestError(403, "access_denied")
            payload = reader.read(uid, projects, *target)
            status = 200
        except RequestError as exc:
            status, payload = exc.status, {"error": {"code": exc.code}}
        except OSError:
            return
        body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode()
        headers = (f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\n"
                   f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                   "Cache-Control: no-store\r\nConnection: close\r\n")
        if status == 405:
            headers += "Allow: GET\r\n"
        try:
            client.settimeout(IO_SECONDS)
            client.sendall(headers.encode() + b"\r\n" + body)
        except OSError:
            pass


def _serve(listener, reader, readers, stop):
    try:
        while not stop.is_set():
            try:
                client, _ = listener.accept()
            except TimeoutError:
                continue
            _serve_client(client, reader, readers)
    except Exception:
        _LOG.error("API locale : consultation indisponible.")
    finally:
        listener.close()


@contextmanager
def serve_jobs_api(store: SQLiteQueue):
    config = store.settings.jobs_api
    if config is None:
        yield
        return
    if len(os.fsencode(config.directory / SOCKET_NAME)) > 107 or not hasattr(socket, "SO_PEERCRED"):
        raise OSError("Socket Unix de consultation indisponible.")
    fd = open_private_directory(config.directory, expected_mode=0o710)
    identity = None
    try:
        with (closing(sqlite3.connect((store.root / DB_NAME).as_uri() + "?mode=ro",
                                     uri=True, timeout=0, isolation_level=None,
                                     check_same_thread=False)) as db,
              socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener):
            db.execute("SELECT json_extract('{}', '$.code')").fetchone()
            db.execute("PRAGMA query_only = ON")
            listener.bind(f"/proc/self/fd/{fd}/{SOCKET_NAME}")
            identity = os.stat(SOCKET_NAME, dir_fd=fd, follow_symlinks=False)
            group = os.fstat(fd).st_gid
            if identity.st_gid != group:
                os.chown(SOCKET_NAME, -1, group, dir_fd=fd, follow_symlinks=False)
            os.chmod(SOCKET_NAME, 0o660, dir_fd=fd)
            listener.listen(8)
            listener.settimeout(0.1)
            stop = Event()
            thread = Thread(target=_serve, args=(listener, JobReader(store, db),
                                                dict(config.readers), stop))
            thread.start()
            try:
                yield
            finally:
                stop.set()
                thread.join()
    except sqlite3.Error as exc:
        raise OSError("Lecture SQLite indisponible pour l'API locale.") from exc
    finally:
        try:
            if identity is not None:
                try:
                    current = os.stat(SOCKET_NAME, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    if stat.S_ISSOCK(current.st_mode) and os.path.samestat(identity, current):
                        os.unlink(SOCKET_NAME, dir_fd=fd)
        finally:
            os.close(fd)
