from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

import auth
import tickets
from db import pool, redis_client
from init_db import init_tables


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open()
    with pool.connection() as conn:
        init_tables(conn)
    yield
    pool.close()
    redis_client.close()


app = FastAPI(title="Support Ticket System", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(tickets.router)


@app.get("/", include_in_schema=False)
def serve_ui():
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/health", tags=["System"])
def health():
    redis_ok = redis_client.ping()
    with pool.connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1;")
    return {"postgres": True, "redis": redis_ok}
