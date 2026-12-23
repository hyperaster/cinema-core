# -*- coding: utf-8 -*-
"""Authentication endpoints (single-admin setup, login, logout, profile update)."""
from __future__ import annotations

from typing import Any

from app.auth import AuthService, hash_password, verify_password
from app.db import DataStore


def handle_auth(
    method: str,
    path: str,
    body: dict[str, Any],
    user: dict[str, Any] | None,
    store: DataStore,
    auth: AuthService,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    headers: dict[str, str] = {}

    if method == "GET" and path == "/api/auth/status":
        return 200, {"setup_required": not store.has_any_user()}, headers

    if method == "POST" and path == "/api/auth/setup":
        if store.has_any_user():
            return 409, {"error": "管理员账号已初始化，请直接登录"}, headers
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        pw_hash = hash_password(password)
        created = store.create_initial_admin(username, pw_hash)
        full = store.get_user_by_id(created["id"], include_secrets=True) or created
        token = auth.sign_token(full)
        headers["Set-Cookie"] = AuthService.build_set_cookie(token)
        return 200, {"user": created}, headers

    if method == "POST" and path == "/api/auth/login":
        if not store.has_any_user():
            return 400, {"error": "尚未初始化管理员账号", "setup_required": True}, headers
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        found = store.get_user_by_username(username, include_secrets=True)
        if not found or not found.get("is_admin") or not verify_password(found["password_hash"], password):
            return 401, {"error": "账号或密码错误"}, headers
        token = auth.sign_token(found)
        headers["Set-Cookie"] = AuthService.build_set_cookie(token)
        public_user = store.get_user_by_id(found["id"])
        return 200, {"user": public_user}, headers

    if method == "POST" and path == "/api/auth/logout":
        if user:
            store.bump_token_version(int(user["id"]))
        headers["Set-Cookie"] = AuthService.build_clear_cookie()
        return 200, {"ok": True}, headers

    if not user:
        return 401, {"error": "请先登录", "setup_required": not store.has_any_user()}, headers

    if method == "GET" and path == "/api/auth/me":
        pub = store.get_user_by_id(int(user["id"]))
        return 200, {"user": pub}, headers

    if method == "POST" and path == "/api/auth/username":
        new_name = str(body.get("username") or "").strip()
        updated = store.update_username(int(user["id"]), new_name)
        return 200, {"user": updated}, headers

    if method == "POST" and path == "/api/auth/password":
        cur_pw = str(body.get("current_password") or "")
        new_pw = str(body.get("new_password") or "")
        full = store.get_user_by_id(int(user["id"]), include_secrets=True)
        if not full or not verify_password(full["password_hash"], cur_pw):
            return 400, {"error": "当前密码不正确"}, headers
        updated_full = store.update_password(int(user["id"]), hash_password(new_pw))
        token = auth.sign_token(updated_full)
        headers["Set-Cookie"] = AuthService.build_set_cookie(token)
        pub = store.get_user_by_id(int(user["id"]))
        return 200, {"user": pub}, headers

    return 404, {"error": "接口不存在"}, headers
