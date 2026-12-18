"""Пул Postgres и пара коротких запросов."""

import hashlib
from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import ConnectionPool

from nimbus.config import database_url

_pool = None


def pool():
    global _pool
    if _pool is None:
        def setup(conn):
            conn.row_factory = dict_row
            conn.autocommit = True

        _pool = ConnectionPool(
            database_url(),
            min_size=1,
            max_size=8,
            kwargs={"autocommit": True},
            configure=setup,
            open=True,
        )
    return _pool


def fetchone(sql, params=()):
    with pool().connection() as conn:
        return conn.execute(sql, params).fetchone()


def fetchall(sql, params=()):
    with pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def execute(sql, params=()):
    with pool().connection() as conn:
        return conn.execute(sql, params)


@contextmanager
def transaction():
    with pool().connection() as conn:
        with conn.transaction():
            yield conn


def apply_schema():
    text = Path(__file__).resolve().with_name("schema.sql").read_text(encoding="utf-8")
    parts = [part.strip() for part in text.split(";") if part.strip()]
    with pool().connection() as conn:
        # Два сервиса стартуют вместе, пусть схему применяет один.
        conn.execute("SELECT pg_advisory_lock(%s)", (84128412,))
        try:
            for part in parts:
                conn.execute(part)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (84128412,))


def lock_key(user_id, dialog_id):
    digest = hashlib.sha256(f"{user_id}:{dialog_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def jsonb(value):
    return Json(value)
