"""Postgres access. `tx()` is one transaction: it commits on success and rolls back on any error."""
import pathlib
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb  # noqa: F401  (re-exported for callers)
from psycopg_pool import ConnectionPool

from . import config

pool = None


def init():
    global pool
    pool = ConnectionPool(config.DATABASE_URL, min_size=2, max_size=config.DB_POOL,
                          kwargs={"row_factory": dict_row}, open=True)
    pool.wait(timeout=60)
    schema = (pathlib.Path(__file__).parent / "schema.sql").read_text()
    with tx() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(4242)")  # two instances starting together take turns
        cur.execute(schema)


@contextmanager
def tx():
    with pool.connection() as conn:
        with conn.cursor() as cur:
            yield cur


def audit(cur, tenant, actor, kind, ref, inputs=None, decision=None, policy_version=None):
    cur.execute(
        "INSERT INTO audit_log (tenant, actor, kind, ref, inputs, decision, policy_version)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (tenant, actor, kind, ref, Jsonb(inputs or {}), Jsonb(decision or {}), policy_version))
