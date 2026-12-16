"""Helpers for local smoke tests; never print credentials or access tokens."""
import json
import os
import secrets
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4
import psycopg
from dotenv import dotenv_values

CONFIG = {**dotenv_values(Path(__file__).resolve().parents[1] / ".env"), **os.environ}
INTERNAL_KEY = CONFIG.get("EVENTHUB_INTERNAL_KEY")
IDENTITY_DB = "postgresql://eventhub:eventhub_local@127.0.0.1:5436/eventhub_identity"


def call(port, path, body=None, headers=None):
    req = Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode() if body is not None else None,
                  method="POST" if body is not None else "GET", headers={"Content-Type":"application/json", **(headers or {})})
    with urlopen(req, timeout=8) as response:
        return json.load(response)


def bearer(token):
    return {"Authorization": "Bearer " + token}


def create_user(role):
    email = f"smoke-{uuid4()}@example.test"
    password = secrets.token_urlsafe(24)
    user = call(8004,"/register",{"email":email,"password":password,"display_name":"Smoke test","role":role})
    token = call(8004,"/login",{"email":email,"password":password})["access_token"]
    return user["user_id"], token


def admin_token():
    return call(8004,"/login",{"email":CONFIG["IDENTITY_ADMIN_EMAIL"],"password":CONFIG["IDENTITY_ADMIN_PASSWORD"]})["access_token"]


def clean_users(ids):
    with psycopg.connect(IDENTITY_DB) as conn:
        for user_id in ids:
            conn.execute("DELETE FROM identity_sessions WHERE user_id=%s", (user_id,))
            conn.execute("DELETE FROM identity_users WHERE user_id=%s", (user_id,))
