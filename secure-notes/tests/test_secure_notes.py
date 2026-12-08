import hashlib

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA87PrivateKey

CONFIG = {
    "fastapi": {"title": "secure-notes"},
    "server_auth": {
        "issuer": "http://notes.local",
        "audience": "notes",
        "auto_create_admin": True,
        "admin_email": "admin@notes.local",
        "admin_password": "secret",
        "admin_role": "admin",
        "algorithm": "ML-DSA-87",
        "supported_wallet_algorithms": ["ML-DSA-87"],
    },
    "auth_client": {
        "enabled": True,
        "issuer": "http://notes.local",
        "audience": "notes",
        # post-quantum only: a classical signature is never accepted
        "accepted_algorithms": ["ML-DSA-87"],
    },
}


@pytest.fixture
def harness(make_container, make_client, monkeypatch):
    container = make_container("pico_fastapi", "pico_server_auth", "pico_client_auth", config=CONFIG)
    client = make_client(container)

    # In production the validator fetches the JWKS over HTTP from the issuer.
    # Here issuer and API are the same in-process app: capture the key set
    # up front and hand it to the validator without touching the network.
    from pico_client_auth.jwks_client import JWKSClient

    jwks = client.get("/api/v1/auth/jwks").json()

    async def _fetch_captured(self):
        self._keys = {k["kid"]: k for k in jwks["keys"]}
        self._fetched_at = float("inf")

    monkeypatch.setattr(JWKSClient, "_fetch_keys", _fetch_captured)
    return client, container


def login(client) -> dict:
    r = client.post("/api/v1/auth/login", json={"email": "admin@notes.local", "password": "secret"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_reads_are_public(harness):
    client, _ = harness
    assert client.get("/api/v1/notes").status_code == 200


def test_writes_require_a_token(harness):
    client, _ = harness
    assert client.post("/api/v1/notes", json={"text": "x"}).status_code == 401


def test_full_flow_with_issued_token(harness):
    client, _ = harness
    headers = login(client)
    note_id = client.post("/api/v1/notes", json={"text": "rotate the tokens"}, headers=headers).json()["id"]
    assert {"id": note_id, "text": "rotate the tokens"} in client.get("/api/v1/notes").json()
    assert client.delete(f"/api/v1/notes/{note_id}", headers=headers).json() == {"deleted": note_id}


def test_delete_requires_admin_role(harness):
    client, container = harness
    from pico_server_auth import TokenIssuer

    # same issuer, valid signature, but role=user: create is allowed, delete is not
    token = container.get(TokenIssuer).issue_access_token(subject="eve@notes.local", role="user")
    headers = {"Authorization": f"Bearer {token}"}
    note_id = client.post("/api/v1/notes", json={"text": "mine"}, headers=headers).json()["id"]
    assert client.delete(f"/api/v1/notes/{note_id}", headers=headers).status_code == 403


def test_tokens_are_post_quantum(harness):
    client, _ = harness
    token = login(client)["Authorization"].removeprefix("Bearer ")
    assert jwt.get_unverified_header(token)["alg"] == "ML-DSA-87"
    key = client.get("/api/v1/auth/jwks").json()["keys"][0]
    assert (key["kty"], key["alg"]) == ("AKP", "ML-DSA-87")


def test_classical_signature_is_rejected(harness):
    client, _ = harness
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {"sub": "eve", "iss": "http://notes.local", "aud": "notes", "exp": 4_000_000_000, "role": "admin"}
    token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "forged"})
    r = client.post("/api/v1/notes", json={"text": "x"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert "not accepted" in r.json()["detail"]


def test_post_quantum_wallet_login(harness):
    client, _ = harness
    wallet = MLDSA87PrivateKey.generate()
    public_key = wallet.public_key().public_bytes_raw()
    address = hashlib.sha256(public_key).hexdigest()

    nonce = client.post("/api/v1/auth/challenge", json={"address": address}).json()["challenge"]
    r = client.post(
        "/api/v1/auth/sign-in",
        json={
            "address": address,
            "public_key": public_key.hex(),
            "signature": wallet.sign(nonce.encode()).hex(),
            "challenge": nonce,
            "algorithm": "ML-DSA-87",
        },
    )
    assert r.status_code == 200, r.text

    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.post("/api/v1/notes", json={"text": "signed by a wallet"}, headers=headers).status_code == 200
