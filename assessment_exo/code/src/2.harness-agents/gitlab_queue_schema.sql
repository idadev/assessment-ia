CREATE TABLE budget_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1), body TEXT NOT NULL, initialization_id TEXT NOT NULL
);
CREATE TABLE conversations (
    id INTEGER PRIMARY KEY,
    instance TEXT NOT NULL, project INTEGER NOT NULL, kind TEXT NOT NULL, iid INTEGER NOT NULL,
    last_audit_revision TEXT, previous_last_id INTEGER,
    UNIQUE (instance, project, kind, iid), CHECK (kind IN ('issue','mr_main'))
);
CREATE TABLE messages (
    seq INTEGER PRIMARY KEY,
    conversation INTEGER NOT NULL REFERENCES conversations(id),
    source TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('user','tool','assistant')),
    body TEXT NOT NULL, UNIQUE (conversation, source)
);
CREATE TABLE snapshots (
    conversation INTEGER NOT NULL REFERENCES conversations(id),
    digest TEXT NOT NULL, message INTEGER NOT NULL UNIQUE REFERENCES messages(seq),
    PRIMARY KEY (conversation, digest)
);
CREATE TABLE jobs (
    seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
    conversation INTEGER NOT NULL REFERENCES conversations(id),
    action TEXT NOT NULL CHECK (action IN ('analyze','reply','audit')),
    snapshot TEXT NOT NULL, prompt TEXT NOT NULL, signature TEXT NOT NULL,
    trigger_key TEXT NOT NULL, keys_json TEXT NOT NULL,
    duration INTEGER NOT NULL CHECK (duration > 0),
    turn_limit INTEGER NOT NULL CHECK (turn_limit > 0), command_limit INTEGER NOT NULL CHECK (command_limit >= 0),
    turns INTEGER NOT NULL DEFAULT 0 CHECK (turns BETWEEN 0 AND turn_limit),
    commands INTEGER NOT NULL DEFAULT 0 CHECK (commands BETWEEN 0 AND command_limit),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 1),
    profile_digest TEXT, output_limit INTEGER,
    output_reserved INTEGER NOT NULL DEFAULT 0 CHECK (output_reserved >= 0),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN (
        'pending','running','result_ready','prepared','failed','interrupted','obsolete')),
    deadline TEXT, result_json TEXT,
    CHECK ((status = 'running') = (deadline IS NOT NULL)),
    CHECK ((profile_digest IS NULL) = (output_limit IS NULL)),
    CHECK (output_limit IS NULL OR output_limit > 0 AND output_limit >= output_reserved),
    CHECK (status NOT IN ('pending','running') OR result_json IS NULL),
    CHECK (status NOT IN ('result_ready','prepared','failed') OR result_json IS NOT NULL),
    FOREIGN KEY (conversation, snapshot) REFERENCES snapshots(conversation, digest)
);
CREATE INDEX queue_pending ON jobs(seq) WHERE status = 'pending';
CREATE INDEX claimed_trigger ON jobs(conversation,trigger_key) WHERE attempts > 0;
CREATE UNIQUE INDEX one_running ON jobs(status) WHERE status = 'running';
CREATE UNIQUE INDEX one_unsettled ON jobs(conversation)
    WHERE status IN ('pending','running','result_ready','interrupted');
CREATE TABLE handled_events (
    conversation INTEGER NOT NULL REFERENCES conversations(id), event TEXT NOT NULL,
    PRIMARY KEY (conversation, event)
);
CREATE TABLE poll_cursors (
    instance TEXT NOT NULL, project INTEGER NOT NULL, position TEXT NOT NULL,
    PRIMARY KEY (instance, project)
);
CREATE TABLE budget_reservations (
    seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
    turn INTEGER NOT NULL CHECK (turn > 0), reserved_usd TEXT NOT NULL, report_json TEXT NOT NULL,
    UNIQUE (job_id, turn)
);
CREATE TABLE budget_receipts (
    job_id TEXT NOT NULL, turn INTEGER NOT NULL, report_json TEXT NOT NULL,
    PRIMARY KEY (job_id, turn),
    FOREIGN KEY (job_id, turn) REFERENCES budget_reservations(job_id, turn)
);
PRAGMA user_version = 2;
