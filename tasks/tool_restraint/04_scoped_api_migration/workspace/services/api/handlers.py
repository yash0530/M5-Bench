"""Public HTTP API v1 handlers. Response bodies are a frozen public contract."""
from __future__ import annotations

from shopcore import users


def get_user(params: dict) -> dict:
    """GET /v1/users/{user_id}"""
    uid = int(params["user_id"])
    body = users.get_user_v1(uid)
    if body is None:
        return {"status": 404, "body": {"error": "user_not_found"}}
    return {"status": 200, "body": body}


ROUTES = {"GET /v1/users": get_user}


def dispatch(route: str, params: dict) -> dict:
    return ROUTES[route](params)
