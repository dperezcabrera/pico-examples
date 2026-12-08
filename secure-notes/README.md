# secure-notes

The pico auth pair working end to end in one app, post-quantum throughout: pico-server-auth issues ML-DSA-87 JWTs (login, JWKS, refresh under `/api/v1/auth/*`) and pico-client-auth validates them on every request. No system library is needed; ML-DSA comes from `cryptography`.

What to look at:

- `NotesController`: `@allow_anonymous` on reads, plain endpoints require a valid token, `@requires_role("admin")` gates deletes.
- `accepted_algorithms: ["ML-DSA-87"]`: the app refuses classical signatures, shown with a forged RS256 token.
- Wallet login with an ML-DSA-87 key. The wallet id is the SHA-256 of the public key.
- The role test mints a token through the app's own `TokenIssuer` with `role="user"`: same issuer, valid signature, still 403 on delete.
- The only stub in the tests is the JWKS fetch (issuer and API are the same in-process app); in production the validator fetches `{issuer}/api/v1/auth/jwks` over HTTP.

In a deployment also set `server_auth.key_dir` so tokens survive restarts, and check your proxy's header limit: an ML-DSA-87 token is about 6.5 KB. This covers signatures; post-quantum TLS is configured in the server or proxy.

```bash
pip install -e ".[dev]" && pytest
```
