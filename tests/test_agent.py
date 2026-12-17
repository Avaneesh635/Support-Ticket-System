import uuid

from db import redis_client
from tickets import STATS_CACHE_KEY


def _customer_headers(client):
    redis_client.delete("st:rate:login:testclient")
    username = f"cust_{uuid.uuid4().hex[:6]}"
    creds = {"username": username, "password": "secret123"}
    assert client.post("/auth/register", json=creds).status_code == 201
    token = client.post("/auth/login", json=creds).json()["access_token"]
    return username, {"Authorization": f"Bearer {token}"}


def test_customer_blocked_from_agent_routes(client):
    username, headers = _customer_headers(client)
    assert client.get("/tickets/stats", headers=headers).status_code == 403
    assert (
        client.patch(
            "/tickets/1/status",
            json={"status": "resolved"},
            headers=headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/auth/promote",
            json={"username": username},
            headers=headers,
        ).status_code
        == 403
    )


def test_agent_triage_and_redis_stats_cache(client, agent_headers):
    _, cust_headers = _customer_headers(client)
    created = client.post(
        "/tickets",
        json={"title": "API 502 error", "description": "Happens on upload", "priority": "high"},
        headers=cust_headers,
    )
    assert created.status_code == 201
    ticket_id = created.json()["id"]

    redis_client.delete(STATS_CACHE_KEY)
    miss = client.get("/tickets/stats", headers=agent_headers)
    assert miss.status_code == 200
    assert miss.json()["source"] == "postgres"

    hit = client.get("/tickets/stats", headers=agent_headers)
    assert hit.status_code == 200
    assert hit.json()["source"] == "redis"

    patched = client.patch(
        f"/tickets/{ticket_id}/status",
        json={"status": "resolved"},
        headers=agent_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "resolved"

    after_patch = client.get("/tickets/stats", headers=agent_headers)
    assert after_patch.status_code == 200
    assert after_patch.json()["source"] == "postgres"

    assert client.delete(f"/tickets/{ticket_id}", headers=agent_headers).status_code == 200


def test_agent_can_promote_customer(client, agent_headers):
    username, _ = _customer_headers(client)
    res = client.post("/auth/promote", json={"username": username}, headers=agent_headers)
    assert res.status_code == 200
    assert res.json()["role"] == "agent"
