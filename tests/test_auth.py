import uuid

from db import redis_client


def test_register_and_login(client):
    redis_client.delete("st:rate:login:testclient")
    username = f"cust_{uuid.uuid4().hex[:6]}"
    creds = {"username": username, "password": "secret123"}

    reg = client.post("/auth/register", json=creds)
    assert reg.status_code == 201
    assert reg.json()["role"] == "customer"

    login = client.post("/auth/login", json=creds)
    assert login.status_code == 200
    assert "access_token" in login.json()


def test_duplicate_username_returns_400(client):
    username = f"dup_{uuid.uuid4().hex[:6]}"
    creds = {"username": username, "password": "secret123"}

    assert client.post("/auth/register", json=creds).status_code == 201
    assert client.post("/auth/register", json=creds).status_code == 400


def test_wrong_password_returns_401(client):
    redis_client.delete("st:rate:login:testclient")
    res = client.post("/auth/login", json={"username": "nobody_xyz", "password": "wrong"})
    assert res.status_code == 401


def test_login_rate_limit_returns_429(client):
    redis_client.delete("st:rate:login:testclient")
    bad_creds = {"username": "nobody_xyz", "password": "wrong"}

    for _ in range(5):
        assert client.post("/auth/login", json=bad_creds).status_code == 401

    blocked = client.post("/auth/login", json=bad_creds)
    assert blocked.status_code == 429

    redis_client.delete("st:rate:login:testclient")
