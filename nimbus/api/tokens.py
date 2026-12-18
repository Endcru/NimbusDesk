"""Четыре учебных токена из .env. Организация берётся из service_state.json."""

import json
import os

from fastapi import Header, HTTPException

from nimbus.config import service_state_file

_users = None


def users_by_token():
    global _users
    if _users is None:
        state = json.loads(service_state_file().read_text(encoding="utf-8"))
        found = {}
        for row in state["identities"]:
            token = os.environ.get(f"TOKEN_{row['user_id'].upper()}", "").strip()
            if not token or token == "change-me":
                continue
            found[token] = {
                "user_id": row["user_id"],
                "tenant_id": row["tenant_id"],
                "role": row["role"],
                "token": token,
            }
        _users = found
    return _users


def user_from_header(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Нужен bearer-токен")
    token = authorization.split(" ", 1)[1].strip()
    user = users_by_token().get(token)
    if user is None:
        raise HTTPException(status_code=401, detail="Неизвестный токен")
    return user
