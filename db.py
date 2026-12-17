import os
from pathlib import Path

import redis
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

# Load strictly this project's own .env file
load_dotenv(Path(__file__).parent / ".env")

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ["REDIS_URL"]

pool = ConnectionPool(
    conninfo=DATABASE_URL,
    min_size=2,
    max_size=10,
    open=False,
    kwargs={"row_factory": dict_row},
)

redis_client = redis.from_url(
    REDIS_URL,
    decode_responses=True,
    health_check_interval=30,
    socket_connect_timeout=5,
)


def get_db():
    """Borrow a warm Postgres connection from the pool and return it after the request."""
    with pool.connection() as conn:
        yield conn
