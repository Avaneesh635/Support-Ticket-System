import json
from typing import Literal, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import get_current_user, require_agent
from db import get_db, redis_client

router = APIRouter(prefix="/tickets", tags=["Tickets"])

STATS_CACHE_KEY = "st:tickets:stats"


class TicketCreate(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=3, max_length=2000)
    priority: Literal["low", "medium", "high"] = "medium"


class TicketStatusUpdate(BaseModel):
    status: Literal["open", "in_progress", "resolved"]


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


def rate_limit_ticket_creation(current_user: dict = Depends(get_current_user)):
    """Prevent ticket spam: max 5 new tickets per user every 60 seconds."""
    key = f"st:rate:ticket:{current_user['id']}"
    count = redis_client.incr(key)
    if count == 1:
        redis_client.expire(key, 60)
    if count > 5:
        raise HTTPException(
            status_code=429,
            detail="Ticket limit reached. Please wait 60 seconds before creating another.",
        )


def _assert_ticket_access(ticket: dict, current_user: dict):
    """Enforce Ownership + RBAC: only the ticket creator or an agent can access it."""
    if ticket["user_id"] != current_user["id"] and current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Not allowed to access this ticket.")


def _invalidate_stats_cache():
    redis_client.delete(STATS_CACHE_KEY)


@router.post("", status_code=201, dependencies=[Depends(rate_limit_ticket_creation)])
def create_ticket(
    ticket: TicketCreate,
    conn: psycopg.Connection = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO st_tickets (user_id, title, description, priority)
            VALUES (%s, %s, %s, %s)
            RETURNING id, user_id, title, description, priority, status, created_at;
            """,
            (current_user["id"], ticket.title.strip(), ticket.description.strip(), ticket.priority),
        )
        created = cursor.fetchone()
    conn.commit()
    _invalidate_stats_cache()
    created["author"] = current_user["username"]
    return created


# Defined BEFORE /{ticket_id} so FastAPI doesn't parse "stats" as an integer ID
@router.get("/stats")
def ticket_stats(
    conn: psycopg.Connection = Depends(get_db),
    agent: dict = Depends(require_agent),
):
    cached = redis_client.get(STATS_CACHE_KEY)
    if cached is not None:
        data = json.loads(cached)
        data["source"] = "redis"
        return data

    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT status, COUNT(*) AS count FROM st_tickets GROUP BY status;"
        )
        rows = cursor.fetchall()

    counts = {"open": 0, "in_progress": 0, "resolved": 0}
    for row in rows:
        counts[row["status"]] = row["count"]
    counts["total"] = sum(counts.values())

    redis_client.set(STATS_CACHE_KEY, json.dumps(counts), ex=60)
    counts["source"] = "postgres"
    return counts


@router.get("")
def list_tickets(
    status: Optional[Literal["open", "in_progress", "resolved"]] = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=10, ge=1, le=50),
    conn: psycopg.Connection = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    offset = (page - 1) * limit
    conditions = []
    params = []

    if current_user["role"] != "agent":
        conditions.append("t.user_id = %s")
        params.append(current_user["id"])

    if status is not None:
        conditions.append("t.status = %s")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT
            t.id, t.user_id, u.username AS author,
            t.title, t.description, t.priority, t.status, t.created_at
        FROM st_tickets t
        INNER JOIN st_users u ON t.user_id = u.id
        {where_sql}
        ORDER BY t.created_at DESC, t.id DESC
        LIMIT %s OFFSET %s;
    """
    params.extend([limit, offset])

    with conn.cursor() as cursor:
        cursor.execute(query, tuple(params))
        return cursor.fetchall()


@router.get("/{ticket_id}")
def get_ticket_detail(
    ticket_id: int,
    conn: psycopg.Connection = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                t.id, t.user_id, u.username AS author,
                t.title, t.description, t.priority, t.status, t.created_at
            FROM st_tickets t
            INNER JOIN st_users u ON t.user_id = u.id
            WHERE t.id = %s;
            """,
            (ticket_id,),
        )
        ticket = cursor.fetchone()

        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")

        _assert_ticket_access(ticket, current_user)

        cursor.execute(
            """
            SELECT
                c.id, c.ticket_id, c.author_id,
                u.username AS author, u.role AS author_role,
                c.body, c.created_at
            FROM st_comments c
            INNER JOIN st_users u ON c.author_id = u.id
            WHERE c.ticket_id = %s
            ORDER BY c.created_at ASC, c.id ASC;
            """,
            (ticket_id,),
        )
        comments = cursor.fetchall()

    ticket["comments"] = comments
    return ticket


@router.post("/{ticket_id}/comments", status_code=201)
def add_comment(
    ticket_id: int,
    comment: CommentCreate,
    conn: psycopg.Connection = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id, user_id FROM st_tickets WHERE id = %s;",
            (ticket_id,),
        )
        ticket = cursor.fetchone()

        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")

        _assert_ticket_access(ticket, current_user)

        cursor.execute(
            """
            INSERT INTO st_comments (ticket_id, author_id, body)
            VALUES (%s, %s, %s)
            RETURNING id, ticket_id, author_id, body, created_at;
            """,
            (ticket_id, current_user["id"], comment.body.strip()),
        )
        created = cursor.fetchone()
    conn.commit()
    created["author"] = current_user["username"]
    created["author_role"] = current_user["role"]
    return created


@router.patch("/{ticket_id}/status")
def update_ticket_status(
    ticket_id: int,
    body: TicketStatusUpdate,
    conn: psycopg.Connection = Depends(get_db),
    agent: dict = Depends(require_agent),
):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE st_tickets SET status = %s
            WHERE id = %s
            RETURNING id, user_id, title, priority, status, created_at;
            """,
            (body.status, ticket_id),
        )
        updated = cursor.fetchone()
    conn.commit()

    if updated is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")

    _invalidate_stats_cache()
    return updated


@router.delete("/{ticket_id}")
def delete_ticket(
    ticket_id: int,
    conn: psycopg.Connection = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    with conn.cursor() as cursor:
        cursor.execute("SELECT id, user_id FROM st_tickets WHERE id = %s;", (ticket_id,))
        ticket = cursor.fetchone()

        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")

        _assert_ticket_access(ticket, current_user)

        cursor.execute("DELETE FROM st_tickets WHERE id = %s;", (ticket_id,))
    conn.commit()
    _invalidate_stats_cache()
    return {"message": f"Ticket {ticket_id} deleted."}
