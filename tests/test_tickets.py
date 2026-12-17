import uuid

from db import redis_client


def _auth_headers(client):
    redis_client.delete("st:rate:login:testclient")
    username = f"user_{uuid.uuid4().hex[:6]}"
    creds = {"username": username, "password": "secret123"}
    assert client.post("/auth/register", json=creds).status_code == 201
    token = client.post("/auth/login", json=creds).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_create_list_comment_and_delete_ticket(client):
    headers = _auth_headers(client)

    created = client.post(
        "/tickets",
        json={"title": "Cannot export CSV", "description": "Button spins forever", "priority": "high"},
        headers=headers,
    )
    assert created.status_code == 201
    ticket_id = created.json()["id"]

    listed = client.get("/tickets?page=1&limit=10", headers=headers)
    assert listed.status_code == 200
    assert any(t["id"] == ticket_id for t in listed.json())

    comment = client.post(
        f"/tickets/{ticket_id}/comments",
        json={"body": "Happens in Firefox too."},
        headers=headers,
    )
    assert comment.status_code == 201

    detail = client.get(f"/tickets/{ticket_id}", headers=headers)
    assert detail.status_code == 200
    assert len(detail.json()["comments"]) == 1
    assert detail.json()["comments"][0]["body"] == "Happens in Firefox too."

    assert client.delete(f"/tickets/{ticket_id}", headers=headers).status_code == 200
    assert client.get(f"/tickets/{ticket_id}", headers=headers).status_code == 404


def test_ownership_blocks_other_customer(client):
    owner_headers = _auth_headers(client)
    other_headers = _auth_headers(client)

    created = client.post(
        "/tickets",
        json={"title": "Private billing issue", "description": "Secret invoice", "priority": "medium"},
        headers=owner_headers,
    )
    assert created.status_code == 201
    ticket_id = created.json()["id"]

    assert client.get(f"/tickets/{ticket_id}", headers=other_headers).status_code == 403
    assert (
        client.post(
            f"/tickets/{ticket_id}/comments",
            json={"body": "Sneaky reply"},
            headers=other_headers,
        ).status_code
        == 403
    )
    assert client.delete(f"/tickets/{ticket_id}", headers=other_headers).status_code == 403

    assert client.delete(f"/tickets/{ticket_id}", headers=owner_headers).status_code == 200


def test_missing_ticket_returns_404(client):
    headers = _auth_headers(client)
    assert client.get("/tickets/9999999", headers=headers).status_code == 404
