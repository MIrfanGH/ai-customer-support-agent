"""Postgres checkpointer for /agent/ask conversation memory (LangGraph's PostgresSaver).

LangGraph saves the agent's state after every step under a thread_id, in tables in the
same database as the app, so a conversation survives a server restart.
"""
from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

# What PostgresSaver needs from each connection: autocommit (it manages its own writes),
# no server-side prepared statements, and rows returned as dicts.
CONNECTION_KWARGS = {"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}


@contextmanager
def checkpointer() -> Iterator[PostgresSaver]:
    """Open a small connection pool and yield a PostgresSaver on it; the pool closes on exit."""
    # open=False: the pool is opened by this with-block, not in the constructor
    with ConnectionPool(settings.database_url, max_size=5, kwargs=CONNECTION_KWARGS, open=False) as pool:
        yield PostgresSaver(pool)
