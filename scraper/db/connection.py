"""PostgreSQL connection pool, opened on first use."""
import os

from psycopg_pool import ConnectionPool

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://swim:swim@localhost:5434/swim")

# Module-level pool instance — None until first call to get_pool()
_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    """
    Returns the shared connection pool, creating it on first call.

    min_size=1 — always keep at least one connection open.
    max_size=5 — never open more than 5 simultaneous connections.
                 For a scraper this is generous; a single connection
                 would work, but 5 leaves room if you parallelize later.
    """
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            DATABASE_URL,
            min_size=1,
            max_size=5,
            kwargs={"autocommit": False}  # explicit transaction control
        )
    return _pool


def get_conn():
    """
    Context manager that borrows a connection from the pool.

    Usage:
        with get_conn() as conn:
            conn.execute("SELECT ...")

    The connection is automatically returned to the pool when the
    'with' block exits — whether normally or via exception.
    Uncommitted transactions are rolled back on exception.
    """
    return get_pool().connection()


def close_pool() -> None:
    """
    Closes all connections in the pool.
    Call this on clean shutdown (e.g. end of scraper run).
    """
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
