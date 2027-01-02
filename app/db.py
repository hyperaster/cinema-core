# -*- coding: utf-8 -*-
"""SQLite data layer with versioned schema migrations for CINEMA HUB."""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from app.config import DEFAULT_SETTINGS, SECRET_SETTING_KEYS, is_secret_placeholder

SCHEMA_VERSION = 1


def _coerce_int(value: Any, default: int = 0, *, field: str = "数值", minimum: int | None = None) -> int:
    """Treat JSON null/blank as default, reject booleans/non-numeric text with ValueError (mapped to 400)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field}必须为整数")
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field}必须为整数")
    if minimum is not None:
        n = max(minimum, n)
    return n


def _coerce_bool(value: Any, default: bool = False, *, field: str = "开关") -> bool:
    """Parse API boolean fields without treating the string "false" as truthy."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on", "enabled"):
            return True
        if s in ("0", "false", "no", "off", "disabled", ""):
            return False
    raise ValueError(f"{field}必须为布尔值")


def _coerce_str_list(value: Any, *, field: str = "列表") -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, dict)):
        raise ValueError(f"{field}必须为数组")
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field}必须为数组")
    out: list[str] = []
    for item in value:
        if item is None:
            continue
        s = str(item).strip()
        if s:
            out.append(s)
    return out


def _coerce_id_list(value: Any, *, field: str = "索引器编号列表") -> list[int]:
    if value is None:
        return []
    if isinstance(value, (str, dict, bytes)):
        raise ValueError(f"{field}必须为数组")
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field}必须为数组")
    out: list[int] = []
    for item in value:
        if isinstance(item, bool):
            raise ValueError(f"{field}仅支持整数编号")
        if isinstance(item, int):
            n = item
        elif isinstance(item, str) and item.strip().isdigit():
            n = int(item.strip())
        else:
            raise ValueError(f"{field}仅支持整数编号")
        if n < 0:
            raise ValueError(f"{field}不能包含负数")
        out.append(n)
    return out

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 1,
    token_version INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS indexers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    adapter_type TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    categories_json TEXT NOT NULL DEFAULT '["movie","tv","anime"]',
    base_url TEXT NOT NULL DEFAULT '',
    api_key TEXT NOT NULL DEFAULT '',
    rss_url TEXT NOT NULL DEFAULT '',
    yaml_content TEXT NOT NULL DEFAULT '',
    use_proxy INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 50,
    timeout_sec INTEGER NOT NULL DEFAULT 20,
    last_status TEXT NOT NULL DEFAULT 'idle',
    last_error TEXT NOT NULL DEFAULT '',
    last_latency_ms INTEGER NOT NULL DEFAULT 0,
    last_checked_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_type TEXT NOT NULL,
    anime_kind TEXT NOT NULL DEFAULT 'tv',
    tmdb_id TEXT NOT NULL DEFAULT '',
    bgm_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    original_title TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    poster_url TEXT NOT NULL DEFAULT '',
    season INTEGER NOT NULL DEFAULT 1,
    total_episodes INTEGER NOT NULL DEFAULT 0,
    current_episode INTEGER NOT NULL DEFAULT 0,
    episode_offset INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ongoing',
    enabled INTEGER NOT NULL DEFAULT 1,
    indexer_ids_json TEXT NOT NULL DEFAULT '[]',
    rss_url TEXT NOT NULL DEFAULT '',
    subgroup TEXT NOT NULL DEFAULT '',
    include_rules_json TEXT NOT NULL DEFAULT '[]',
    exclude_rules_json TEXT NOT NULL DEFAULT '[]',
    last_episode_at INTEGER NOT NULL DEFAULT 0,
    last_checked_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS download_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    torrent_hash TEXT NOT NULL DEFAULT '',
    torrent_tag TEXT NOT NULL DEFAULT '',
    torrent_name TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL,
    anime_kind TEXT NOT NULL DEFAULT '',
    tmdb_id TEXT NOT NULL DEFAULT '',
    bgm_id TEXT NOT NULL DEFAULT '',
    subscription_id INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    original_title TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    poster_url TEXT NOT NULL DEFAULT '',
    season INTEGER NOT NULL DEFAULT 1,
    episode INTEGER NOT NULL DEFAULT 0,
    episode_offset INTEGER NOT NULL DEFAULT 0,
    is_season_pack INTEGER NOT NULL DEFAULT 0,
    indexer_id INTEGER NOT NULL DEFAULT 0,
    indexer_name TEXT NOT NULL DEFAULT '',
    download_url TEXT NOT NULL DEFAULT '',
    save_path TEXT NOT NULL DEFAULT '',
    target_path TEXT NOT NULL DEFAULT '',
    organize_mode TEXT NOT NULL DEFAULT 'hardlink',
    status TEXT NOT NULL DEFAULT 'queued',
    progress REAL NOT NULL DEFAULT 0.0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    error_msg TEXT NOT NULL DEFAULT '',
    files_json TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS organize_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL DEFAULT 0,
    media_type TEXT NOT NULL,
    anime_kind TEXT NOT NULL DEFAULT '',
    src_path TEXT NOT NULL,
    dst_path TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    subscription_id INTEGER NOT NULL DEFAULT 0,
    season INTEGER NOT NULL DEFAULT 0,
    episode INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS metadata_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON download_tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_media ON download_tasks(media_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_subs_media ON subscriptions(media_type, status);
CREATE INDEX IF NOT EXISTS idx_logs_created ON organize_logs(created_at DESC);
"""


def _now() -> int:
    return int(time.time())


def _line_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _migrate_eztv_yaml_params(yaml_text: str) -> str:
    """Inject imdb_id/limit into EZTV YAML search.params while preserving existing structure."""
    text = str(yaml_text or "")
    if not text.strip() or "{imdb_num}" in text or "{imdb_id}" in text:
        return text
    trailing_nl = text.endswith("\n")
    lines = text.splitlines()

    search_idx = -1
    search_indent = 0
    for i, line in enumerate(lines):
        m = re.match(r"^([ \t]*)search\s*:\s*(?:#.*)?$", line)
        if m:
            search_idx = i
            search_indent = len(m.group(1))
            break
    if search_idx < 0:
        return text

    def _is_ignorable(line: str) -> bool:
        stripped = line.strip()
        return not stripped or stripped.startswith("#")

    search_end = len(lines)
    for i in range(search_idx + 1, len(lines)):
        if _is_ignorable(lines[i]):
            continue
        if _line_indent(lines[i]) <= search_indent:
            search_end = i
            break

    params_idx = -1
    params_indent = 0
    params_rest = ""
    for i in range(search_idx + 1, search_end):
        m = re.match(r"^([ \t]*)params\s*:\s*(.*)$", lines[i])
        if m and len(m.group(1)) > search_indent:
            params_idx = i
            params_indent = len(m.group(1))
            params_rest = m.group(2).strip()
            break

    def _finish(new_lines: list[str]) -> str:
        out = "\n".join(new_lines)
        return out + "\n" if trailing_nl else out

    if params_idx < 0:
        child_indent = search_indent + 2
        for i in range(search_idx + 1, search_end):
            if _is_ignorable(lines[i]):
                continue
            child_indent = _line_indent(lines[i])
            break
        prefix = " " * child_indent
        entry_prefix = " " * (child_indent + 2)
        insert_lines = [
            f"{prefix}params:",
            f'{entry_prefix}imdb_id: "{{imdb_num}}"',
            f'{entry_prefix}limit: "100"',
        ]
        return _finish(lines[: search_idx + 1] + insert_lines + lines[search_idx + 1 :])

    params_prefix = lines[params_idx][:params_indent]

    # Inline flow mapping: params: { q: "{query}" } or params: {}
    m_flow = re.match(r"^(\{.*\})(\s*#.*)?$", params_rest)
    if m_flow:
        flow_part = m_flow.group(1)
        comment = m_flow.group(2) or ""
        inner = flow_part[1:-1].strip()
        if not inner:
            entry_prefix = " " * (params_indent + 2)
            replacement = [
                f"{params_prefix}params:{comment}",
                f'{entry_prefix}imdb_id: "{{imdb_num}}"',
                f'{entry_prefix}limit: "100"',
            ]
            return _finish(lines[:params_idx] + replacement + lines[params_idx + 1 :])
        additions: list[str] = []
        for key, val in (("imdb_id", '"{imdb_num}"'), ("limit", '"100"')):
            key_re = re.compile(rf"((?:^|,)\s*{key}\s*:\s*)(?:\"[^\"]*\"|'[^']*'|[^,}}]+)")
            if key_re.search(inner):
                inner = key_re.sub(lambda m, v=val: m.group(1) + v, inner)
            else:
                additions.append(f"{key}: {val}")
        if additions:
            inner = (inner.rstrip() + ", " + ", ".join(additions)) if inner.rstrip() else ", ".join(additions)
        lines[params_idx] = f"{params_prefix}params: {{{inner}}}{comment}"
        return _finish(lines)

    # Block mapping under params:
    params_end = search_end
    for i in range(params_idx + 1, search_end):
        if _is_ignorable(lines[i]):
            continue
        if _line_indent(lines[i]) <= params_indent:
            params_end = i
            break

    child_indent = params_indent + 2
    last_data_idx = params_idx
    for i in range(params_idx + 1, params_end):
        if _is_ignorable(lines[i]):
            continue
        child_indent = _line_indent(lines[i])
        last_data_idx = i
        break
    for i in range(params_idx + 1, params_end):
        if not _is_ignorable(lines[i]):
            last_data_idx = i

    entry_prefix = " " * child_indent
    imdb_idx = -1
    limit_idx = -1
    for i in range(params_idx + 1, params_end):
        if re.match(r"^\s+imdb_id\s*:", lines[i]):
            imdb_idx = i
        elif re.match(r"^\s+limit\s*:", lines[i]):
            limit_idx = i

    insert_lines: list[str] = []
    if imdb_idx >= 0:
        pre = lines[imdb_idx][: _line_indent(lines[imdb_idx])]
        lines[imdb_idx] = f'{pre}imdb_id: "{{imdb_num}}"'
    else:
        insert_lines.append(f'{entry_prefix}imdb_id: "{{imdb_num}}"')
    if limit_idx >= 0:
        pre = lines[limit_idx][: _line_indent(lines[limit_idx])]
        lines[limit_idx] = f'{pre}limit: "100"'
    else:
        insert_lines.append(f'{entry_prefix}limit: "100"')

    if insert_lines:
        insert_at = last_data_idx + 1
        lines[insert_at:insert_at] = insert_lines
    return _finish(lines)


class DataStore:
    """Thread-safe SQLite store with versioned migrations and clean domain accessors."""

    def __init__(self, data_dir: str):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.db_path = os.path.join(self.data_dir, "cinema.db")
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            con = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
            con.row_factory = sqlite3.Row
            try:
                con.execute("PRAGMA journal_mode=WAL;")
                con.execute("PRAGMA foreign_keys=ON;")
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    def _init_db(self) -> None:
        with self._conn() as con:
            con.executescript(_MIGRATION_V1)
            row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if not row:
                con.execute(
                    "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            sec = con.execute("SELECT value FROM meta WHERE key='jwt_secret'").fetchone()
            if not sec:
                con.execute(
                    "INSERT INTO meta(key, value) VALUES ('jwt_secret', ?)",
                    (secrets.token_hex(32),),
                )

            # Idempotent organize_logs schema migration (V1 DBs lack dispatch metadata).
            log_columns = {
                str(r["name"]) for r in con.execute("PRAGMA table_info(organize_logs)").fetchall()
            }
            for col_name, col_def in (
                ("subscription_id", "INTEGER NOT NULL DEFAULT 0"),
                ("season", "INTEGER NOT NULL DEFAULT 0"),
                ("episode", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col_name not in log_columns:
                    con.execute(f"ALTER TABLE organize_logs ADD COLUMN {col_name} {col_def}")
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_sub_ep "
                "ON organize_logs(subscription_id, status, season, episode, created_at DESC)"
            )

            # One-time built-in indexer migration (Decision #7).
            self._migrate_builtin_indexers_v2(con)

    @staticmethod
    def _migrate_builtin_indexers_v2(con: sqlite3.Connection) -> None:
        migrated = con.execute(
            "SELECT value FROM meta WHERE key='indexer_migration_v2'"
        ).fetchone()
        if migrated:
            return

        eztv_rows = con.execute(
            "SELECT id, yaml_content FROM indexers "
            "WHERE adapter_type = 'yaml' "
            "AND (lower(name) LIKE '%eztv%' OR lower(base_url) LIKE '%eztv%')"
        ).fetchall()
        for idx_row in eztv_rows:
            yaml_text = str(idx_row["yaml_content"] or "")
            if "{imdb_num}" in yaml_text or "{imdb_id}" in yaml_text:
                continue
            updated = _migrate_eztv_yaml_params(yaml_text)
            if updated and updated != yaml_text:
                con.execute(
                    "UPDATE indexers SET yaml_content = ? WHERE id = ?",
                    (updated, int(idx_row["id"])),
                )

        con.execute(
            "UPDATE indexers SET enabled = 0, last_status = 'error', last_error = ?, updated_at = ? "
            "WHERE enabled = 1 AND ("
            "lower(base_url) LIKE '%solidtorrents%' OR "
            "lower(base_url) LIKE '%bitsearch%' OR "
            "lower(name) LIKE '%solidtorrents%'"
            ")",
            (
                "全镜像长期超时已自动停用，如需尝试可手动重新启用",
                _now(),
            ),
        )

        con.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('indexer_migration_v2', '1')"
        )

    # ---- Auth / User (Single-admin model) ----

    def get_jwt_secret(self) -> str:
        with self._conn() as con:
            row = con.execute("SELECT value FROM meta WHERE key='jwt_secret'").fetchone()
            return str(row["value"]) if row else ""

    def has_any_user(self) -> bool:
        with self._conn() as con:
            row = con.execute("SELECT COUNT(1) AS c FROM users").fetchone()
            return bool(row and int(row["c"]) > 0)

    def create_initial_admin(self, username: str, password_hash: str) -> dict[str, Any]:
        uname = username.strip()
        if not uname or " " in uname or len(uname) < 2 or len(uname) > 48:
            raise ValueError("管理员账号长度需为 2 至 48 位且不含空格")
        now = _now()
        with self._conn() as con:
            row = con.execute("SELECT COUNT(1) AS c FROM users").fetchone()
            if row and int(row["c"]) > 0:
                raise ValueError("管理员账号已存在，请直接登录")
            cur = con.execute(
                "INSERT INTO users(username, password_hash, is_admin, token_version, created_at, updated_at) "
                "VALUES (?, ?, 1, 1, ?, ?)",
                (uname, password_hash, now, now),
            )
            uid = int(cur.lastrowid)
        return self.get_user_by_id(uid) or {}

    def get_user_by_id(self, uid: int, include_secrets: bool = False) -> Optional[dict[str, Any]]:
        with self._conn() as con:
            row = con.execute("SELECT * FROM users WHERE id = ?", (int(uid),)).fetchone()
            if not row:
                return None
            return self._row_to_user(row, include_secrets)

    def get_user_by_username(self, username: str, include_secrets: bool = False) -> Optional[dict[str, Any]]:
        with self._conn() as con:
            row = con.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
            if not row:
                return None
            return self._row_to_user(row, include_secrets)

    def update_username(self, uid: int, new_username: str) -> dict[str, Any]:
        uname = new_username.strip()
        if not uname or " " in uname or len(uname) < 2 or len(uname) > 48:
            raise ValueError("账号长度需为 2 至 48 位且不含空格")
        now = _now()
        with self._conn() as con:
            try:
                con.execute(
                    "UPDATE users SET username = ?, updated_at = ? WHERE id = ?",
                    (uname, now, int(uid)),
                )
            except sqlite3.IntegrityError:
                raise ValueError("该登录账号已被占用")
        return self.get_user_by_id(uid) or {}

    def update_password(self, uid: int, new_hash: str) -> dict[str, Any]:
        now = _now()
        with self._conn() as con:
            con.execute(
                "UPDATE users SET password_hash = ?, token_version = token_version + 1, updated_at = ? WHERE id = ?",
                (new_hash, now, int(uid)),
            )
        return self.get_user_by_id(uid, include_secrets=True) or {}

    def bump_token_version(self, uid: int) -> None:
        with self._conn() as con:
            con.execute(
                "UPDATE users SET token_version = token_version + 1, updated_at = ? WHERE id = ?",
                (_now(), int(uid)),
            )

    @staticmethod
    def _row_to_user(row: sqlite3.Row, include_secrets: bool) -> dict[str, Any]:
        d = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "is_admin": bool(row["is_admin"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }
        if include_secrets:
            d["password_hash"] = str(row["password_hash"])
            d["token_version"] = int(row["token_version"])
        return d

    # ---- Settings ----

    @staticmethod
    def _sanitize_display_setting(key: str, val: Any) -> Any:
        default = DEFAULT_SETTINGS.get(key)
        if key == "browse_layout":
            return "waterfall" if str(val or "").strip().lower() == "waterfall" else "pagination"
        if key == "card_density":
            v = str(val or "").strip().lower()
            return v if v in ("comfortable", "standard", "compact") else "standard"
        if key == "page_size":
            try:
                n = int(val)
            except Exception:
                return 30
            if n in (30, 50, 80, 100):
                return n
            if n <= 40:
                return 30
            if n <= 65:
                return 50
            if n <= 90:
                return 80
            return 100
        if isinstance(default, bool):
            if isinstance(val, bool):
                return val
            if isinstance(val, (int, float)):
                return bool(val)
            if isinstance(val, str):
                s = val.strip().lower()
                if s in ("1", "true", "yes", "on", "enabled"):
                    return True
                if s in ("0", "false", "no", "off", "disabled", ""):
                    return False
            return default
        if key == "global_exclude_keywords":
            if isinstance(val, str):
                raw_items: Any = val.replace("\n", ",").split(",")
            elif isinstance(val, (list, tuple)):
                raw_items = val
            else:
                raw_items = default if isinstance(default, list) else []
            out: list[str] = []
            for item in raw_items:
                kw = str(item or "").strip()
                if kw and kw not in out:
                    out.append(kw)
            return out
        if key == "bd_special_policy":
            v = str(val or "").strip().lower()
            return v if v in ("season00", "ignore") else "season00"
        if key == "bd_extra_policy":
            v = str(val or "").strip().lower()
            return v if v in ("ignore", "extras") else "ignore"
        if key == "bd_theme_music_policy":
            v = str(val or "").strip().lower()
            return v if v in ("ignore", "theme_music") else "ignore"
        if key == "notify_channel":
            v = str(val or "").strip().lower()
            return v if v in ("ntfy", "email") else "ntfy"
        if key == "mail_security":
            v = str(val or "").strip().lower()
            return v if v in ("none", "starttls", "ssl") else "none"
        if key in ("mail_to", "mail_relay_host", "mail_from", "mail_username"):
            return str(val or "").strip()
        if key == "mail_subject_prefix":
            return str(val or "").strip()[:64]
        if key == "mail_password":
            return "" if val is None else str(val)
        if key in ("emby_lib_movie", "emby_lib_tv", "emby_lib_anime"):
            return str(val or "").strip()[:128]
        if key in ("qb_tag_movie", "qb_tag_tv", "qb_tag_anime"):
            tag = str(val or "").strip().replace(",", "-").strip()[:48]
            return tag or str(DEFAULT_SETTINGS.get(key) or "")
        _int_specs = {
            "qb_poll_interval_sec": (30, 10, 3600),
            "sub_poll_minutes": (30, 1, 1440),
            "stalled_days": (14, 1, 365),
            "organize_min_video_mb": (40, 0, 100000),
        }
        if key in _int_specs:
            default, lo, hi = _int_specs[key]
            try:
                if isinstance(val, bool):
                    raise ValueError
                n = int(val)
            except (TypeError, ValueError):
                return default
            return max(lo, min(hi, n))
        if isinstance(default, str):
            return "" if val is None else str(val)
        return val

    def get_settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        stored_keys: set[str] = set()
        with self._conn() as con:
            for row in con.execute("SELECT key, value_json FROM settings"):
                try:
                    k = str(row["key"])
                    stored_keys.add(k)
                    out[k] = self._sanitize_display_setting(k, json.loads(row["value_json"]))
                except Exception:
                    pass
        out["browse_layout"] = self._sanitize_display_setting("browse_layout", out.get("browse_layout"))
        out["card_density"] = self._sanitize_display_setting("card_density", out.get("card_density"))
        out["page_size"] = self._sanitize_display_setting("page_size", out.get("page_size"))
        # Migration: drop legacy 'HC' default exclude keyword that blocked Chinese HD/WEB releases
        gkw = out.get("global_exclude_keywords")
        if isinstance(gkw, list) and [str(x) for x in gkw] == ["720p", "720P", "CAM", "TS", "HC", "TC"]:
            out["global_exclude_keywords"] = ["720p", "720P", "CAM", "TS", "TC"]
        # Seamless migration from legacy tpl_series -> tpl_tv & tpl_anime_tv
        legacy_series = str(out.get("tpl_series") or "").strip()
        if legacy_series:
            if "tpl_tv" not in stored_keys:
                out["tpl_tv"] = legacy_series
            if "tpl_anime_tv" not in stored_keys:
                out["tpl_anime_tv"] = legacy_series
        return out

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        with self._conn() as con:
            current = self.get_settings()
            effective_patch = dict(patch)
            # Keep legacy tpl_series aligned if tpl_tv is updated without explicit tpl_series
            if "tpl_tv" in effective_patch and "tpl_series" not in effective_patch:
                effective_patch["tpl_series"] = effective_patch["tpl_tv"]

            for key, val in effective_patch.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                if key in SECRET_SETTING_KEYS and (val is None or is_secret_placeholder(val)):
                    continue
                val = self._sanitize_display_setting(key, val)
                current[key] = val
                con.execute(
                    "INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
                    (key, json.dumps(val, ensure_ascii=False), now),
                )
            for key in SECRET_SETTING_KEYS:
                if effective_patch.get(f"clear_{key}"):
                    current[key] = ""
                    con.execute(
                        "INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
                        (key, json.dumps(""), now),
                    )
        return self.get_settings()

    # ---- Indexers ----

    def list_indexers(self, include_secrets: bool = False) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM indexers ORDER BY priority ASC, id ASC"
            ).fetchall()
            items = [self._row_to_indexer(r, include_secrets) for r in rows]

        def _cat_rank(it: dict[str, Any]) -> tuple[int, int, int]:
            cats = set(it.get("categories") or [])
            # Order strictly top-to-bottom: 电影 -> 电影+电视剧 -> 电视剧 -> 综合 -> 动画片
            if cats == {"movie"}:
                grp = 0
            elif "movie" in cats and "tv" in cats and "anime" not in cats:
                grp = 1
            elif cats == {"tv"}:
                grp = 2
            elif "movie" in cats or "tv" in cats:
                grp = 3
            else:
                grp = 4
            return (grp, int(it.get("priority") or 50), int(it.get("id") or 0))

        items.sort(key=_cat_rank)
        return items

    def get_indexer(self, indexer_id: int, include_secrets: bool = False) -> Optional[dict[str, Any]]:
        with self._conn() as con:
            row = con.execute("SELECT * FROM indexers WHERE id = ?", (int(indexer_id),)).fetchone()
            return self._row_to_indexer(row, include_secrets) if row else None

    def create_indexer(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("索引器名称不能为空")
        adapter = str(payload.get("adapter_type") or "").strip().lower()
        if adapter not in ("yaml", "rss", "torznab"):
            raise ValueError("索引器类型仅支持 yaml / rss / torznab")
        cats = self._normalize_categories(payload.get("categories"))
        enabled = _coerce_bool(payload.get("enabled"), True, field="启用状态")
        use_proxy = _coerce_bool(payload.get("use_proxy"), False, field="代理开关")
        raw_api_key = str(payload.get("api_key") or "").strip()
        api_key = "" if is_secret_placeholder(raw_api_key) else raw_api_key
        now = _now()
        with self._conn() as con:
            try:
                cur = con.execute(
                    "INSERT INTO indexers(name, adapter_type, enabled, categories_json, base_url, api_key, rss_url, "
                    "yaml_content, use_proxy, priority, timeout_sec, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        name,
                        adapter,
                        1 if enabled else 0,
                        json.dumps(cats),
                        str(payload.get("base_url") or "").strip(),
                        api_key,
                        str(payload.get("rss_url") or "").strip(),
                        str(payload.get("yaml_content") or ""),
                        1 if use_proxy else 0,
                        _coerce_int(payload.get("priority"), 50, field="优先级"),
                        max(5, min(90, _coerce_int(payload.get("timeout_sec"), 20, field="超时时间"))),
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"索引器名称「{name}」已存在")
            idx_id = int(cur.lastrowid)
        return self.get_indexer(idx_id) or {}

    def update_indexer(self, indexer_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_indexer(indexer_id, include_secrets=True)
        if not existing:
            raise ValueError("索引器不存在")
        name = str(payload.get("name", existing["name"])).strip()
        if not name:
            raise ValueError("索引器名称不能为空")
        adapter = str(payload.get("adapter_type", existing["adapter_type"])).strip().lower()
        if adapter not in ("yaml", "rss", "torznab"):
            raise ValueError("索引器类型仅支持 yaml / rss / torznab")
        cats = self._normalize_categories(payload.get("categories", existing["categories"]))
        api_key = existing["api_key"]
        if payload.get("clear_api_key"):
            api_key = ""
        elif "api_key" in payload:
            raw_key = str(payload["api_key"] or "").strip()
            if raw_key and not is_secret_placeholder(raw_key):
                api_key = raw_key
        enabled = _coerce_bool(payload.get("enabled"), bool(existing["enabled"]), field="启用状态")
        use_proxy = _coerce_bool(payload.get("use_proxy"), bool(existing["use_proxy"]), field="代理开关")
        now = _now()
        with self._conn() as con:
            try:
                con.execute(
                    "UPDATE indexers SET name=?, adapter_type=?, enabled=?, categories_json=?, base_url=?, "
                    "api_key=?, rss_url=?, yaml_content=?, use_proxy=?, priority=?, timeout_sec=?, updated_at=? "
                    "WHERE id=?",
                    (
                        name,
                        adapter,
                        1 if enabled else 0,
                        json.dumps(cats),
                        str(payload.get("base_url", existing["base_url"]) or "").strip(),
                        api_key,
                        str(payload.get("rss_url", existing["rss_url"]) or "").strip(),
                        str(payload.get("yaml_content", existing["yaml_content"]) or ""),
                        1 if use_proxy else 0,
                        _coerce_int(payload.get("priority", existing["priority"]), int(existing["priority"]), field="优先级"),
                        max(5, min(90, _coerce_int(payload.get("timeout_sec", existing["timeout_sec"]), int(existing["timeout_sec"]), field="超时时间"))),
                        now,
                        int(indexer_id),
                    ),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"索引器名称「{name}」已被占用")
        return self.get_indexer(indexer_id) or {}

    def delete_indexer(self, indexer_id: int) -> bool:
        with self._conn() as con:
            cur = con.execute("DELETE FROM indexers WHERE id = ?", (int(indexer_id),))
            return cur.rowcount > 0

    def update_indexer_health(self, indexer_id: int, status: str, latency_ms: int, error: str = "") -> None:
        with self._conn() as con:
            con.execute(
                "UPDATE indexers SET last_status=?, last_latency_ms=?, last_error=?, last_checked_at=? WHERE id=?",
                (status, int(latency_ms), error[:500], _now(), int(indexer_id)),
            )

    @staticmethod
    def _normalize_categories(raw: Any) -> list[str]:
        valid = ("movie", "tv", "anime")
        if isinstance(raw, list):
            out = [c for c in valid if c in raw]
            return out or list(valid)
        return list(valid)

    @staticmethod
    def _row_to_indexer(row: sqlite3.Row, include_secrets: bool) -> dict[str, Any]:
        try:
            cats = json.loads(row["categories_json"])
        except Exception:
            cats = ["movie", "tv", "anime"]
        d = {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "adapter_type": str(row["adapter_type"]),
            "enabled": bool(row["enabled"]),
            "categories": cats,
            "base_url": str(row["base_url"]),
            "api_key_set": bool(row["api_key"]),
            "api_key": str(row["api_key"]) if include_secrets else "",
            "rss_url": str(row["rss_url"]),
            "yaml_content": str(row["yaml_content"]),
            "use_proxy": bool(row["use_proxy"]),
            "priority": int(row["priority"]),
            "timeout_sec": int(row["timeout_sec"]),
            "last_status": str(row["last_status"]),
            "last_error": str(row["last_error"]),
            "last_latency_ms": int(row["last_latency_ms"]),
            "last_checked_at": int(row["last_checked_at"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }
        return d

    # ---- Download Tasks ----

    def create_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        raw_progress = payload.get("progress")
        if raw_progress in (None, ""):
            progress = 0.0
        else:
            if isinstance(raw_progress, bool):
                raise ValueError("progress必须为数值")
            try:
                progress = float(raw_progress)
            except (TypeError, ValueError):
                raise ValueError("progress必须为数值")
            if not math.isfinite(progress):
                raise ValueError("progress必须为有限数值")
            progress = max(0.0, min(100.0, progress))
        is_season_pack = _coerce_bool(payload.get("is_season_pack"), False, field="合集标记")
        with self._conn() as con:
            cur = con.execute(
                "INSERT INTO download_tasks("
                "torrent_hash, torrent_tag, torrent_name, media_type, anime_kind, tmdb_id, bgm_id, "
                "subscription_id, title, original_title, year, poster_url, season, episode, episode_offset, "
                "is_season_pack, indexer_id, indexer_name, download_url, save_path, target_path, "
                "organize_mode, status, progress, size_bytes, error_msg, files_json, created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(payload.get("torrent_hash") or ""),
                    str(payload.get("torrent_tag") or ""),
                    str(payload.get("torrent_name") or ""),
                    str(payload.get("media_type") or "movie"),
                    str(payload.get("anime_kind") or ""),
                    str(payload.get("tmdb_id") or ""),
                    str(payload.get("bgm_id") or ""),
                    _coerce_int(payload.get("subscription_id"), 0, field="subscription_id"),
                    str(payload.get("title") or ""),
                    str(payload.get("original_title") or ""),
                    str(payload.get("year") or ""),
                    str(payload.get("poster_url") or ""),
                    _coerce_int(payload.get("season"), 1, field="季号", minimum=0),
                    _coerce_int(payload.get("episode"), 0, field="集号", minimum=0),
                    _coerce_int(payload.get("episode_offset"), 0, field="集偏移"),
                    1 if is_season_pack else 0,
                    _coerce_int(payload.get("indexer_id"), 0, field="indexer_id"),
                    str(payload.get("indexer_name") or ""),
                    str(payload.get("download_url") or ""),
                    str(payload.get("save_path") or ""),
                    str(payload.get("target_path") or ""),
                    str(payload.get("organize_mode") or "move"),
                    str(payload.get("status") or "queued"),
                    progress,
                    _coerce_int(payload.get("size_bytes"), 0, field="size_bytes", minimum=0),
                    str(payload.get("error_msg") or ""),
                    json.dumps(payload.get("files") or [], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            tid = int(cur.lastrowid)
        return self.get_task(tid) or {}

    def get_task(self, task_id: int) -> Optional[dict[str, Any]]:
        with self._conn() as con:
            row = con.execute("SELECT * FROM download_tasks WHERE id = ?", (int(task_id),)).fetchone()
            return self._row_to_task(row) if row else None

    def list_tasks(self, media_type: str = "", limit: int = 100) -> list[dict[str, Any]]:
        with self._conn() as con:
            if media_type:
                rows = con.execute(
                    "SELECT * FROM download_tasks WHERE media_type = ? ORDER BY created_at DESC LIMIT ?",
                    (media_type, int(limit)),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM download_tasks ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def list_active_tasks(self) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM download_tasks WHERE status IN ('queued', 'downloading') ORDER BY id ASC"
            ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def list_non_final_tasks(self) -> list[dict[str, Any]]:
        """Return all tasks whose status is not 'organized' or 'deleted' for directory collision checks."""
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM download_tasks WHERE status NOT IN ('organized', 'deleted') ORDER BY id ASC"
            ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def update_task(self, task_id: int, **fields: Any) -> Optional[dict[str, Any]]:
        allowed = {
            "torrent_hash", "torrent_tag", "torrent_name", "save_path", "target_path",
            "status", "progress", "size_bytes", "error_msg", "files_json", "season",
            "episode", "episode_offset", "anime_kind", "title", "original_title", "year",
            "organize_mode",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k == "files":
                sets.append("files_json = ?")
                vals.append(json.dumps(v, ensure_ascii=False))
            elif k in allowed:
                sets.append(f"{k} = ?")
                vals.append(v)
        if not sets:
            return self.get_task(task_id)
        sets.append("updated_at = ?")
        vals.append(_now())
        vals.append(int(task_id))
        with self._conn() as con:
            con.execute(f"UPDATE download_tasks SET {', '.join(sets)} WHERE id = ?", vals)
        return self.get_task(task_id)

    def delete_task(self, task_id: int) -> bool:
        with self._conn() as con:
            cur = con.execute("DELETE FROM download_tasks WHERE id = ?", (int(task_id),))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
        try:
            files = json.loads(row["files_json"])
        except Exception:
            files = []
        return {
            "id": int(row["id"]),
            "torrent_hash": str(row["torrent_hash"]),
            "torrent_tag": str(row["torrent_tag"]),
            "torrent_name": str(row["torrent_name"]),
            "media_type": str(row["media_type"]),
            "anime_kind": str(row["anime_kind"]),
            "tmdb_id": str(row["tmdb_id"]),
            "bgm_id": str(row["bgm_id"]),
            "subscription_id": int(row["subscription_id"]),
            "title": str(row["title"]),
            "original_title": str(row["original_title"]),
            "year": str(row["year"]),
            "poster_url": str(row["poster_url"]),
            "season": int(row["season"]),
            "episode": int(row["episode"]),
            "episode_offset": int(row["episode_offset"]),
            "is_season_pack": bool(row["is_season_pack"]),
            "indexer_id": int(row["indexer_id"]),
            "indexer_name": str(row["indexer_name"]),
            "download_url": str(row["download_url"]),
            "save_path": str(row["save_path"]),
            "target_path": str(row["target_path"]),
            "organize_mode": str(row["organize_mode"]),
            "status": str(row["status"]),
            "progress": float(row["progress"]),
            "size_bytes": int(row["size_bytes"]),
            "error_msg": str(row["error_msg"]),
            "files": files,
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    # ---- Organize Logs ----

    def add_organize_log(
        self,
        task_id: int,
        media_type: str,
        anime_kind: str,
        src_path: str,
        dst_path: str,
        mode: str,
        status: str,
        message: str = "",
        *,
        subscription_id: int = 0,
        season: int = 0,
        episode: int = 0,
    ) -> None:
        with self._conn() as con:
            con.execute(
                "INSERT INTO organize_logs(task_id, media_type, anime_kind, src_path, dst_path, mode, status, message, "
                "subscription_id, season, episode, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    int(task_id),
                    media_type,
                    anime_kind,
                    src_path,
                    dst_path,
                    mode,
                    status,
                    message[:500],
                    int(subscription_id or 0),
                    int(season or 0),
                    int(episode or 0),
                    _now(),
                ),
            )

    def list_organize_logs(self, media_type: str = "", limit: int = 80) -> list[dict[str, Any]]:
        with self._conn() as con:
            if media_type:
                rows = con.execute(
                    "SELECT * FROM organize_logs WHERE media_type = ? ORDER BY created_at DESC LIMIT ?",
                    (media_type, int(limit)),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM organize_logs ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [dict(r) for r in rows]

    # ---- Subscriptions CRUD & Stalled Detection ----

    def list_subscriptions(
        self,
        media_type: str = "",
        *,
        status_filter: str = "",
        anime_kind: str = "",
        stalled_days: int = 14,
    ) -> list[dict[str, Any]]:
        now = _now()
        cutoff = now - max(1, int(stalled_days)) * 86400
        sql = "SELECT * FROM subscriptions WHERE 1=1"
        params: list[Any] = []
        if media_type:
            sql += " AND media_type = ?"
            params.append(media_type)
        if anime_kind:
            sql += " AND anime_kind = ?"
            params.append(anime_kind)
        if status_filter in ("ongoing", "completed", "paused"):
            sql += " AND status = ?"
            params.append(status_filter)
        sql += " ORDER BY enabled DESC, updated_at DESC, id DESC"
        with self._conn() as con:
            rows = con.execute(sql, params).fetchall()
            items = [self._row_to_sub(r, now, cutoff) for r in rows]
        if status_filter == "stalled":
            items = [
                i for i in items
                if i["is_stalled"] or i["status"] == "paused" or (not i["enabled"] and i["status"] != "completed")
            ]
        return items

    def get_subscription(self, sub_id: int, stalled_days: int = 14) -> Optional[dict[str, Any]]:
        now = _now()
        cutoff = now - max(1, int(stalled_days)) * 86400
        with self._conn() as con:
            row = con.execute("SELECT * FROM subscriptions WHERE id = ?", (int(sub_id),)).fetchone()
            return self._row_to_sub(row, now, cutoff) if row else None

    def find_existing_subscription(
        self,
        media_type: str,
        *,
        tmdb_id: str = "",
        bgm_id: str = "",
        title: str = "",
        season: int = 1,
    ) -> Optional[dict[str, Any]]:
        with self._conn() as con:
            if tmdb_id:
                row = con.execute(
                    "SELECT * FROM subscriptions WHERE media_type=? AND tmdb_id=? AND season=?",
                    (media_type, str(tmdb_id), int(season)),
                ).fetchone()
                if row:
                    return self._row_to_sub(row, _now(), _now())
            if bgm_id:
                row = con.execute(
                    "SELECT * FROM subscriptions WHERE media_type=? AND bgm_id=? AND season=?",
                    (media_type, str(bgm_id), int(season)),
                ).fetchone()
                if row:
                    return self._row_to_sub(row, _now(), _now())
            if title:
                row = con.execute(
                    "SELECT * FROM subscriptions WHERE media_type=? AND title=? AND season=?",
                    (media_type, title.strip(), int(season)),
                ).fetchone()
                if row:
                    return self._row_to_sub(row, _now(), _now())
        return None

    def create_subscription(self, payload: dict[str, Any]) -> dict[str, Any]:
        media_type = str(payload.get("media_type") or "").strip().lower()
        if media_type not in ("movie", "tv", "anime"):
            raise ValueError("不支持的订阅媒体类型")
        title = str(payload.get("title") or "").strip()
        if not title:
            raise ValueError("订阅作品标题不能为空")
        anime_kind = str(payload.get("anime_kind") or ("tv" if media_type == "anime" else "")).strip().lower()
        if media_type == "anime" and anime_kind not in ("tv", "movie", "ova"):
            anime_kind = "tv"
        if media_type == "movie":
            anime_kind = ""
        status = str(payload.get("status") or "ongoing").strip().lower()
        if status not in ("ongoing", "completed", "paused"):
            raise ValueError("订阅状态仅支持 ongoing / completed / paused")
        total_eps = 1 if media_type == "movie" else _coerce_int(payload.get("total_episodes"), 0, field="总集数", minimum=0)
        season_num = 0 if media_type == "movie" else _coerce_int(payload.get("season"), 1, field="季号", minimum=0)
        enabled = _coerce_bool(payload.get("enabled"), True, field="启用状态")
        indexer_ids = _coerce_id_list(payload.get("indexer_ids"))
        include_rules = _coerce_str_list(payload.get("include_rules"), field="包含规则")
        exclude_rules = _coerce_str_list(payload.get("exclude_rules"), field="排除规则")
        now = _now()
        with self._conn() as con:
            cur = con.execute(
                "INSERT INTO subscriptions("
                "media_type, anime_kind, tmdb_id, bgm_id, title, original_title, year, poster_url, "
                "season, total_episodes, current_episode, episode_offset, status, enabled, "
                "indexer_ids_json, rss_url, subgroup, include_rules_json, exclude_rules_json, "
                "last_episode_at, last_checked_at, created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    media_type,
                    anime_kind,
                    str(payload.get("tmdb_id") or "").strip(),
                    str(payload.get("bgm_id") or "").strip(),
                    title,
                    str(payload.get("original_title") or title).strip(),
                    str(payload.get("year") or "").strip(),
                    str(payload.get("poster_url") or "").strip(),
                    season_num,
                    total_eps,
                    _coerce_int(payload.get("current_episode"), 0, field="当前集数", minimum=0),
                    _coerce_int(payload.get("episode_offset"), 0, field="集偏移"),
                    status,
                    1 if enabled else 0,
                    json.dumps(indexer_ids),
                    str(payload.get("rss_url") or "").strip(),
                    str(payload.get("subgroup") or "").strip(),
                    json.dumps(include_rules, ensure_ascii=False),
                    json.dumps(exclude_rules, ensure_ascii=False),
                    _coerce_int(payload.get("last_episode_at"), 0, field="last_episode_at", minimum=0),
                    0,
                    now,
                    now,
                ),
            )
            sid = int(cur.lastrowid)
        return self.get_subscription(sid) or {}

    def update_subscription(self, sub_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_subscription(sub_id)
        if not existing:
            raise ValueError("订阅记录不存在")
        sets: list[str] = []
        vals: list[Any] = []

        def _normalize_anime_kind(v: Any) -> str:
            existing_mt = str(existing.get("media_type") or "").lower()
            if existing_mt != "anime":
                return str(existing.get("anime_kind") or "")
            k = str(v or "").strip().lower()
            if k in ("tv", "movie", "ova"):
                return k
            old_k = str(existing.get("anime_kind") or "").strip().lower()
            return old_k if old_k in ("tv", "movie", "ova") else "tv"

        def _title(v: Any) -> str:
            value = str(v or "").strip()
            if not value:
                raise ValueError("订阅作品标题不能为空")
            return value

        def _status(v: Any) -> str:
            value = str(v or "").strip().lower()
            if value not in ("ongoing", "completed", "paused"):
                raise ValueError("订阅状态仅支持 ongoing / completed / paused")
            return value

        mapping = {
            "anime_kind": _normalize_anime_kind,
            "tmdb_id": lambda v: str(v or "").strip(),
            "bgm_id": lambda v: str(v or "").strip(),
            "title": _title,
            "original_title": lambda v: str(v or "").strip(),
            "year": lambda v: str(v or "").strip(),
            "poster_url": lambda v: str(v or "").strip(),
            "season": lambda v: _coerce_int(v, int(existing.get("season") or 0), field="季号", minimum=0),
            "total_episodes": lambda v: _coerce_int(v, int(existing.get("total_episodes") or 0), field="总集数", minimum=0),
            "current_episode": lambda v: _coerce_int(v, int(existing.get("current_episode") or 0), field="当前集数", minimum=0),
            "episode_offset": lambda v: _coerce_int(v, int(existing.get("episode_offset") or 0), field="集偏移"),
            "status": _status,
            "enabled": lambda v: 1 if _coerce_bool(v, bool(existing.get("enabled")), field="启用状态") else 0,
            "rss_url": lambda v: str(v or "").strip(),
            "subgroup": lambda v: str(v or "").strip(),
            "last_episode_at": lambda v: _coerce_int(v, int(existing.get("last_episode_at") or 0), field="last_episode_at", minimum=0),
            "last_checked_at": lambda v: _coerce_int(v, int(existing.get("last_checked_at") or 0), field="last_checked_at", minimum=0),
        }
        for k, conv in mapping.items():
            if k in payload:
                sets.append(f"{k} = ?")
                vals.append(conv(payload[k]))
        if "indexer_ids" in payload:
            sets.append("indexer_ids_json = ?")
            vals.append(json.dumps(_coerce_id_list(payload["indexer_ids"])))
        if "include_rules" in payload:
            sets.append("include_rules_json = ?")
            vals.append(json.dumps(_coerce_str_list(payload["include_rules"], field="包含规则"), ensure_ascii=False))
        if "exclude_rules" in payload:
            sets.append("exclude_rules_json = ?")
            vals.append(json.dumps(_coerce_str_list(payload["exclude_rules"], field="排除规则"), ensure_ascii=False))
        if not sets:
            return existing
        sets.append("updated_at = ?")
        vals.append(_now())
        vals.append(int(sub_id))
        with self._conn() as con:
            con.execute(f"UPDATE subscriptions SET {', '.join(sets)} WHERE id = ?", vals)
        return self.get_subscription(sub_id) or {}

    def delete_subscription(self, sub_id: int) -> bool:
        with self._conn() as con:
            cur = con.execute("DELETE FROM subscriptions WHERE id = ?", (int(sub_id),))
            return cur.rowcount > 0

    def list_dispatched_episodes(self, sub_id: int) -> set[tuple[int, int]]:
        now = _now()
        cutoff = now - 600
        log_cutoff = now - 180 * 86400
        sid = int(sub_id)
        with self._conn() as con:
            rows = con.execute(
                "SELECT season, episode FROM download_tasks WHERE subscription_id = ? "
                "AND NOT (torrent_hash = '' AND status = 'downloading' AND created_at < ?) "
                "UNION "
                "SELECT season, episode FROM organize_logs WHERE subscription_id = ? "
                "AND status = 'ok' AND episode > 0 AND created_at >= ?",
                (sid, cutoff, sid, log_cutoff),
            ).fetchall()
            return {(int(r["season"]), int(r["episode"])) for r in rows}

    def list_due_subscriptions(self, poll_minutes: int = 30) -> list[dict[str, Any]]:
        now = _now()
        due_before = now - max(5, int(poll_minutes)) * 60
        with self._conn() as con:
            rows = con.execute(
                "SELECT * FROM subscriptions WHERE enabled = 1 AND status = 'ongoing' AND last_checked_at <= ? ORDER BY last_checked_at ASC",
                (due_before,),
            ).fetchall()
            return [self._row_to_sub(r, now, now) for r in rows]

    @staticmethod
    def _row_to_sub(row: sqlite3.Row, now: int, cutoff: int) -> dict[str, Any]:
        def _jlist(raw: Any) -> list[Any]:
            try:
                v = json.loads(raw)
                return v if isinstance(v, list) else []
            except Exception:
                return []

        enabled = bool(row["enabled"])
        status = str(row["status"])
        total_ep = int(row["total_episodes"])
        cur_ep = int(row["current_episode"])
        last_ep_at = int(row["last_episode_at"])
        created_at = int(row["created_at"])
        ref_ts = last_ep_at if last_ep_at > 0 else created_at
        unfinished = (total_ep == 0) or (cur_ep < total_ep)
        media_type = str(row["media_type"])
        anime_kind = str(row["anime_kind"] or "").strip().lower()
        if media_type == "anime":
            if anime_kind not in ("tv", "movie", "ova"):
                anime_kind = "tv"
        else:
            anime_kind = ""
        is_film_sub = media_type == "movie" or anime_kind == "movie"
        is_stalled = bool(
            not is_film_sub and enabled and status == "ongoing" and unfinished and ref_ts > 0 and ref_ts < cutoff
        )
        days_since = max(0, (now - ref_ts) // 86400) if ref_ts > 0 else 0

        return {
            "id": int(row["id"]),
            "media_type": str(row["media_type"]),
            "anime_kind": anime_kind,
            "tmdb_id": str(row["tmdb_id"]),
            "bgm_id": str(row["bgm_id"]),
            "title": str(row["title"]),
            "original_title": str(row["original_title"]),
            "year": str(row["year"]),
            "poster_url": str(row["poster_url"]),
            "season": int(row["season"]),
            "total_episodes": total_ep,
            "current_episode": cur_ep,
            "episode_offset": int(row["episode_offset"]),
            "status": status,
            "enabled": enabled,
            "indexer_ids": _jlist(row["indexer_ids_json"]),
            "rss_url": str(row["rss_url"]),
            "subgroup": str(row["subgroup"]),
            "include_rules": _jlist(row["include_rules_json"]),
            "exclude_rules": _jlist(row["exclude_rules_json"]),
            "last_episode_at": last_ep_at,
            "last_checked_at": int(row["last_checked_at"]),
            "is_stalled": is_stalled,
            "days_since_update": days_since,
            "created_at": created_at,
            "updated_at": int(row["updated_at"]),
        }

    def get_media_kpi_summary(self, media_type: str, stalled_days: int = 14) -> dict[str, Any]:
        cutoff = _now() - max(1, int(stalled_days)) * 86400
        with self._conn() as con:
            t_active = con.execute(
                "SELECT COUNT(1) FROM download_tasks WHERE media_type=? AND status IN ('queued','downloading')",
                (media_type,),
            ).fetchone()[0]
            t_pending = con.execute(
                "SELECT COUNT(1) FROM download_tasks WHERE media_type=? AND status IN ('organizing','manual','failed')",
                (media_type,),
            ).fetchone()[0]
            t_failed_manual = con.execute(
                "SELECT COUNT(1) FROM download_tasks WHERE media_type=? AND status IN ('manual','failed')",
                (media_type,),
            ).fetchone()[0]
            t_done = con.execute(
                "SELECT COUNT(1) FROM download_tasks WHERE media_type=? AND status='organized'",
                (media_type,),
            ).fetchone()[0]
            idx_rows = con.execute("SELECT enabled, categories_json FROM indexers").fetchall()
            idx_count = 0
            for r in idx_rows:
                if not r["enabled"]:
                    continue
                try:
                    if media_type in json.loads(r["categories_json"]):
                        idx_count += 1
                except Exception:
                    pass
            sub_active = con.execute(
                "SELECT COUNT(1) FROM subscriptions WHERE media_type=? AND enabled=1 AND status='ongoing'",
                (media_type,),
            ).fetchone()[0]
            sub_total = con.execute(
                "SELECT COUNT(1) FROM subscriptions WHERE media_type=?",
                (media_type,),
            ).fetchone()[0]
            sub_completed = con.execute(
                "SELECT COUNT(1) FROM subscriptions WHERE media_type=? AND status='completed'",
                (media_type,),
            ).fetchone()[0]
            sub_stalled = con.execute(
                "SELECT COUNT(1) FROM subscriptions WHERE media_type=? AND ("
                "status='paused' OR (enabled=0 AND status != 'completed') OR ("
                "enabled=1 AND status='ongoing' AND media_type != 'movie' AND anime_kind != 'movie' "
                "AND (total_episodes = 0 OR current_episode < total_episodes) "
                "AND ((last_episode_at > 0 AND last_episode_at < ?) OR (last_episode_at = 0 AND created_at < ?))"
                "))",
                (media_type, cutoff, cutoff),
            ).fetchone()[0]
            anime_kinds = {"tv": 0, "movie": 0, "ova": 0}
            if media_type == "anime":
                for row in con.execute(
                    "SELECT anime_kind, COUNT(1) AS c FROM subscriptions WHERE media_type='anime' GROUP BY anime_kind"
                ).fetchall():
                    k = str(row["anime_kind"] or "").strip().lower()
                    if k not in anime_kinds:
                        k = "tv"
                    anime_kinds[k] += int(row["c"])
            return {
                "downloading": int(t_active),
                "pending_organize": int(t_pending),
                "failed_manual": int(t_failed_manual),
                "organized": int(t_done),
                "indexers": int(idx_count),
                "sub_total": int(sub_total),
                "sub_active": int(sub_active),
                "sub_completed": int(sub_completed),
                "sub_stalled": int(sub_stalled),
                "anime_kinds": anime_kinds,
            }

    # ---- Metadata Cache ----

    def cache_get(self, key: str, *, allow_stale: bool = False) -> Optional[Any]:
        now = _now()
        with self._conn() as con:
            row = con.execute(
                "SELECT payload_json, expires_at FROM metadata_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if not allow_stale and int(row["expires_at"]) < now:
                return None
            try:
                return json.loads(row["payload_json"])
            except Exception:
                return None

    def cache_set(self, key: str, payload: Any, ttl_sec: int = 1800) -> None:
        exp = _now() + max(60, int(ttl_sec))
        with self._conn() as con:
            con.execute(
                "INSERT INTO metadata_cache(cache_key, payload_json, expires_at) VALUES (?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json, expires_at=excluded.expires_at",
                (key, json.dumps(payload, ensure_ascii=False), exp),
            )
            # Keep stale entries up to 7 days for fallback when upstream APIs briefly time out
            con.execute("DELETE FROM metadata_cache WHERE expires_at < ?", (_now() - 7 * 86400,))
