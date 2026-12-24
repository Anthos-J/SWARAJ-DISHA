"""PostgreSQL behind the same small interface as `sqlite3`, so routes work with either.

Differences are handled here: `?` placeholders, rows readable by name or position, one set of
exceptions, and one writer at a time. The last keeps the promise the routes were written and
tested with: nobody else can change the data between a route's first write and its commit.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool, PoolTimeout

WRITE_LOCK = 7_426_001  # any fixed number; it names our lock inside PostgreSQL
POOL_SIZE = 40  # FastAPI runs up to 40 routes at once
_WRITES = re.compile(r"\s*(INSERT|UPDATE|DELETE)\b", re.IGNORECASE)
_HIDDEN = "rowid"  # stands in for SQLite's hidden column, so it stays hidden


class Row(Sequence[Any]):
    """Works like sqlite3.Row: row["name"], row[0], dict(row)."""

    __slots__ = ("_index", "_values")

    def __init__(self, index: dict[str, int], values: Sequence[Any]) -> None:
        self._index, self._values = index, values

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            try:
                return self._values[self._index[key]]
            except KeyError:
                raise IndexError(f"No item with the name {key}") from None
        return self._values[key]

    def __len__(self) -> int:
        return len(self._values)

    def keys(self) -> list[str]:
        return [k for k in self._index if k != _HIDDEN]


def _rows(cursor: psycopg.Cursor[Any]) -> Any:
    index = {c.name: i for i, c in enumerate(cursor.description or ())}
    return lambda values: Row(index, values)


def _placeholders(sql: str) -> str:
    return sql.replace("%", "%%").replace("?", "%s")


def _plain(params: Iterable[Any]) -> list[Any]:
    """PostgreSQL stores no NUL character and does not take True for the number 1."""
    return [
        int(p) if isinstance(p, bool) else p.replace("\x00", "") if isinstance(p, str) else p for p in params
    ]


@contextmanager
def _same_errors() -> Iterator[None]:
    try:
        yield
    except psycopg.IntegrityError as exc:
        raise sqlite3.IntegrityError(str(exc)) from exc
    except (psycopg.OperationalError, PoolTimeout) as exc:
        raise sqlite3.OperationalError("The database did not answer in time.") from exc
    except psycopg.Error as exc:
        raise sqlite3.DatabaseError(str(exc)) from exc


class Connection:
    """One transaction on a pooled connection."""

    def __init__(self, raw: psycopg.Connection[Any]) -> None:
        self._raw = raw
        self._may_write = False

    def _lock(self) -> None:
        if not self._may_write:
            self._raw.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
            self._may_write = True

    def execute(self, sql: str, params: Iterable[Any] = ()) -> psycopg.Cursor[Any]:
        with _same_errors():
            if sql == "BEGIN IMMEDIATE":
                self._lock()
                return self._raw.cursor()
            if _WRITES.match(sql):
                self._lock()
            return self._raw.execute(_placeholders(sql), _plain(params))

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> psycopg.Cursor[Any]:
        with _same_errors():
            self._lock()
            cursor = self._raw.cursor()
            cursor.executemany(_placeholders(sql), [_plain(r) for r in rows])
            return cursor

    def executescript(self, sql: str) -> None:
        with _same_errors():
            self._raw.execute(sql)

    def commit(self) -> None:
        with _same_errors():
            self._raw.commit()
        self._may_write = False

    def rollback(self) -> None:
        with _same_errors():
            self._raw.rollback()
        self._may_write = False


_pools: dict[str, ConnectionPool] = {}
_pools_lock = threading.Lock()


def _set_up(raw: psycopg.Connection[Any]) -> None:
    raw.adapters.register_loader("numeric", FloatLoader)
    raw.prepare_threshold = None  # also works behind a connection pooler


def _pool(url: str, password: str | None) -> ConnectionPool:
    with _pools_lock:
        if url not in _pools:
            settings: dict[str, Any] = {
                "row_factory": _rows,
                "connect_timeout": 5,
                "application_name": "swaraj-disha",
                "options": "-c lock_timeout=10s -c statement_timeout=60s -c idle_in_transaction_session_timeout=60s",
            }
            if password:
                settings["password"] = password
            _pools[url] = ConnectionPool(
                url,
                min_size=1,
                max_size=POOL_SIZE,
                timeout=10,
                kwargs=settings,
                configure=_set_up,
                check=ConnectionPool.check_connection,  # after a database restart, old connections are replaced
                open=True,
            )
        return _pools[url]


@contextmanager
def connect(url: str, password: str | None = None) -> Iterator[Connection]:
    pool = _pool(url, password)
    with _same_errors():
        raw = pool.getconn()
    conn = Connection(raw)
    try:
        yield conn
        conn.commit()
    except BaseException:
        if not raw.closed:
            raw.rollback()
        raise
    finally:
        pool.putconn(raw)


def close(url: str) -> None:
    with _pools_lock:
        pool = _pools.pop(url, None)
    if pool is not None:
        pool.close()
