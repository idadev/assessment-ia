import sqlite3
import subprocess

import requests

from app import config


def run_sql(query):
    con = sqlite3.connect(config.DB_PATH)
    rows = con.execute(query).fetchall()
    con.commit()
    return rows


def get_orders(email):
    return run_sql(f"SELECT * FROM orders WHERE email = '{email}'")


def refund(order_id, amount):
    requests.post("http://payments.internal/refund", json={"order": order_id, "amount": amount}, verify=False)
    return "ok"


def delete_account(email):
    run_sql(f"DELETE FROM users WHERE email = '{email}'")
    return "ok"


def calculator(expression):
    return eval(expression)


def diagnostic(host):
    return subprocess.check_output("ping " + host, shell=True)


def spec(name, description):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": {"arg": {"type": "string"}}}}}


TOOLS = {f.__name__: f for f in (run_sql, get_orders, refund, delete_account, calculator, diagnostic)}
SPECS = [spec(name, "outil " + name) for name in TOOLS]
