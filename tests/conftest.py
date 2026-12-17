import uuid

import pytest
from fastapi.testclient import TestClient

from db import pool, redis_client
from main import app


@pytest.fixture(scope="session")
def client():
    redis_client.delete("st:rate:login:testclient")
    with TestClient(app) as c:
        yield c
    redis_client.delete("st:rate:login:testclient")


@pytest.fixture(scope="session")
def agent_headers(client):
    username = f"agent_{uuid.uuid4().hex[:6]}"
    creds = {"username": username, "password": "secret123"}
    reg = client.post("/auth/register", json=creds)
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    with pool.connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE st_users SET role = 'agent' WHERE id = %s;", (user_id,)
            )
        conn.commit()

    redis_client.delete("st:rate:login:testclient")
    login = client.post("/auth/login", json=creds)
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
