import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import bcrypt
import jwt
import psycopg
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from db import get_db, redis_client

# Load strictly this project's own .env file
load_dotenv()

SECRET_KEY = os.environ["SECRET_KEY"]
ALGORITHM = "HS256"
security = HTTPBearer()

router = APIRouter(prefix="/auth", tags=["Auth"])


class UserCredentials(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=4, max_length=72)


class PromoteRequest(BaseModel):
    username: str


def rate_limit_login(request: Request):
    """Allow max 5 login attempts per IP every 60 seconds using Upstash Redis."""
    ip = request.client.host if request.client else "unknown"
    key = f"st:rate:login:{ip}"

    attempts = redis_client.incr(key)
    if attempts == 1:
        redis_client.expire(key, 60)

    if attempts > 5:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please wait 60 seconds.",
        )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    conn: psycopg.Connection = Depends(get_db),
):
    """Verify JWT signature/expiry, then fetch live user & role from Postgres."""
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload["sub"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired. Please sign in again.")
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid authentication token.")

    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id, username, role FROM st_users WHERE id = %s;",
            (user_id,),
        )
        db_user = cursor.fetchone()

    if db_user is None:
        raise HTTPException(status_code=401, detail="User no longer exists.")

    return db_user


def require_agent(current_user: dict = Depends(get_current_user)):
    """RBAC guard restricting endpoints to support agents."""
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Access denied: Support agents only.")
    return current_user


@router.post("/register", status_code=201)
def register(user: UserCredentials, conn: psycopg.Connection = Depends(get_db)):
    salt = bcrypt.gensalt()
    hashed_pw = bcrypt.hashpw(user.password.encode("utf-8"), salt).decode("utf-8")

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO st_users (username, hashed_pass) VALUES (%s, %s) RETURNING id, username, role;",
                (user.username.strip(), hashed_pw),
            )
            created = cursor.fetchone()
        conn.commit()
    except psycopg.errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(status_code=400, detail="Username already taken.")

    return created


@router.post("/login", dependencies=[Depends(rate_limit_login)])
def login(user: UserCredentials, conn: psycopg.Connection = Depends(get_db)):
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id, username, hashed_pass, role FROM st_users WHERE username = %s;",
            (user.username.strip(),),
        )
        db_user = cursor.fetchone()

    if db_user is None or not bcrypt.checkpw(
        user.password.encode("utf-8"),
        db_user["hashed_pass"].encode("utf-8"),
    ):
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    payload = {
        "sub": str(db_user["id"]),
        "username": db_user["username"],
        "role": db_user["role"],
        "exp": datetime.now(UTC) + timedelta(minutes=30),
    }
    token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
    return {"access_token": token, "token_type": "bearer"}


@router.get("/me")
def me(current_user: dict = Depends(get_current_user)):
    return current_user


@router.post("/promote")
def promote_to_agent(
    body: PromoteRequest,
    conn: psycopg.Connection = Depends(get_db),
    agent: dict = Depends(require_agent),
):
    with conn.cursor() as cursor:
        cursor.execute(
            "UPDATE st_users SET role = 'agent' WHERE username = %s RETURNING id, username, role;",
            (body.username.strip(),),
        )
        updated = cursor.fetchone()
    conn.commit()

    if updated is None:
        raise HTTPException(status_code=404, detail="User not found.")

    return updated
