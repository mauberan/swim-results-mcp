"""db.py: read-only access to the results database.

The server logs in as `mcp_reader` (db/003_readonly_role.sh): it can read only
the v_* views, every transaction is read-only and queries stop after 15 s.
So even the free-form `query_sql` tool cannot change or see anything else.
"""
from __future__ import annotations

import datetime as dt
import decimal
import os
import re
from typing import Any

import psycopg
from psycopg.rows import dict_row
from mcp.server.mcpserver.exceptions import ToolError
from psycopg_pool import ConnectionPool

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://mcp_reader:mcp_reader@localhost:5434/swim")
MAX_ROWS = int(os.environ.get("MCP_MAX_ROWS", "500"))

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=5,
                               kwargs={"row_factory": dict_row, "autocommit": True},
                               open=True)
    return _pool


def _jsonable(v: Any) -> Any:
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    return v


def rows(sql: str, params: dict | None = None, limit: int = MAX_ROWS) -> list[dict]:
    try:
        with pool().connection() as conn:
            cur = conn.execute(sql, params) if params else conn.execute(sql)
            out = cur.fetchmany(limit)
    except psycopg.Error as e:
        # show the database's reason (syntax error, permission denied, timeout) to the model
        msg = (e.diag.message_primary if getattr(e, "diag", None) and e.diag.message_primary else str(e))
        raise ToolError(f"database error: {msg}") from e
    return [{k: _jsonable(v) for k, v in r.items()} for r in out]


def one(sql: str, params: dict | None = None) -> dict | None:
    r = rows(sql, params, 1)
    return r[0] if r else None


# ── input normalisation ─────────────────────────────────────────

# add your language here if clients use its stroke names
_STROKES = {
    "free": "free", "freestyle": "free", "fr": "free", "חופשי": "free",
    "back": "back", "backstroke": "back", "bk": "back", "גב": "back",
    "breast": "breast", "breaststroke": "breast", "br": "breast", "חזה": "breast",
    "fly": "fly", "butterfly": "fly", "פרפר": "fly",
    "im": "im", "individual medley": "im", "medley": "medley", "מעורב אישי": "im", "מעורב": "medley",
}


def stroke(s: str | None) -> str | None:
    if not s:
        return None
    key = s.strip().lower()
    if key not in _STROKES:
        raise ToolError(f"unknown stroke {s!r}; use free, back, breast, fly, im or medley (relay)")
    return _STROKES[key]


def course(s: str | None) -> str | None:
    if not s:
        return None
    key = s.strip().upper()
    key = {"SCM": "SC", "LCM": "LC", "25": "SC", "50": "LC", "SHORT": "SC", "LONG": "LC",
           "25Y": "SCY", "YARDS": "SCY"}.get(key, key)
    if key not in ("SC", "LC", "SCY"):
        raise ToolError(f"unknown pool course {s!r}; use SC (25 m), LC (50 m) or SCY (25 yards)")
    return key


def gender(s: str | None) -> str | None:
    if not s:
        return None
    key = s.strip().upper()
    key = {"MALE": "M", "MEN": "M", "BOYS": "M", "FEMALE": "F", "WOMEN": "F", "GIRLS": "F",
           "MIXED": "MIX", "X": "MIX"}.get(key, key)
    if key not in ("M", "F", "MIX"):
        raise ToolError(f"unknown gender {s!r}; use M, F or MIX")
    return key


# ── guarded free SQL ─────────────────────────────────────────────

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|grant|revoke|truncate|copy|call|do|"
    r"vacuum|analyze|refresh|lock|set|reset|listen|notify|prepare|execute|pg_sleep)\b", re.I)


def checked_select(sql: str) -> str:
    """One SELECT/WITH statement, no writes. The database enforces this as well."""
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        raise ToolError("only one statement is allowed")
    if not re.match(r"(?is)^\s*(select|with)\b", s):
        raise ToolError("only SELECT (or WITH ... SELECT) queries are allowed")
    no_strings = re.sub(r"'(?:''|[^'])*'", "''", s)
    if _FORBIDDEN.search(no_strings):
        raise ToolError("the query contains a keyword that is not allowed in a read-only query")
    return s
