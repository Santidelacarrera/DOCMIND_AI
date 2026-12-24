# Development

## Full stack

```bash
cp .env.example .env       # local-only defaults; works as-is
docker compose up --build  # migrations, api, worker, scheduler, web, db, redis
```

The API and worker mount `./backend` and reload on change. `NEXT_PUBLIC_API_URL` is inlined into the web bundle at **build** time: rebuild the web image after changing it.

## Backend without Docker

```bash
cd backend
pip install --require-hashes -r requirements-lock.txt -r requirements-dev-lock.txt   # same versions and hashes as CI
pip install --no-deps --no-build-isolation -e .
ruff check . && mypy app && pytest --cov=app
```

Two lock files pin every backend dependency, with the hashes pip checks before installing anything:

- `requirements-lock.txt`: what the image installs (the `qdrant`, `vertex` and `embeddings` extras plus `pip` and the `setuptools` build backend from `requirements-build.in`).
- `requirements-dev-lock.txt`: the same versions plus the `dev` extra, for CI and local work. CI installs both files at once, so pip fails if they ever disagree on a version.

Both are compiled with `--universal`: packages that only exist on some systems (`uvloop` on Linux and macOS, `colorama` on Windows) carry a platform marker, so the same commands work on Windows, macOS and Linux.

After changing `pyproject.toml` or `requirements-build.in`, regenerate both with the commands at the top of each file (`uv pip compile …`), the image lock first because the dev lock is constrained by it, and commit them together. Dependabot updates them weekly but may not regenerate them in that order; if its PR leaves the two files with different versions, CI fails on the install step and the fix is to regenerate both by hand.

The suite is hermetic (SQLite, in-memory Redis double, temporary local storage, no broker). Windows application-control policies can block the PostgreSQL driver; this does not affect the suite, and the Docker integration tests cover PostgreSQL.

## Docker integration and browser tests

```bash
cd backend
DOCMIND_INTEGRATION=1 pytest tests/test_docker_integration.py   # needs the compose stack running

cd ../frontend
npm ci && npx playwright install chromium
npm run test:e2e   # E2E_BASE_URL (default :3000) and E2E_API_URL (default :8000)
```

The integration fixture flushes Redis DB 0 between tests: run it only against a disposable stack (use `COMPOSE_PROJECT_NAME` to target a separate project). Rate limits are low by default; raise `RATE_LIMIT_*` when running the browser suite repeatedly.

## SSO with a local test identity provider

The API accepts plain http for `OIDC_ISSUER_URL` and the provider's endpoints only towards the same machine (`localhost`, `127.0.0.1`, `::1`), and never in production. Everything else must be https, because the API sends the client secret to the token endpoint.

That matters when the test provider (Keycloak, Dex and the like) runs in its own container. Inside the compose network the API would reach it at a service name such as `http://keycloak:8080`, which is not loopback, so sign-in answers 503 `SSO_OIDC_UNSAFE_ISSUER` (or `SSO_OIDC_UNSAFE_ENDPOINT` when only the provider's endpoints use such a name). Two setups work:

- Run the API on the host (see [Backend without Docker](#backend-without-docker)) and publish the provider's port, so both the API and the browser reach it at `http://localhost:8080`.
- Keep the API in compose and serve the provider over https under a name that both the containers and the browser resolve, with a local certificate the API trusts. httpx reads `SSL_CERT_FILE` from the API's environment and then uses that file *instead of* its built-in list of public certificate authorities, so the file must hold both: append the local certificate to a copy of certifi's bundle (`python -m certifi` prints its path). A file with only the local certificate breaks the API's other https calls, such as the one to the LLM provider. This is for local development only: never set `SSL_CERT_FILE` this way in staging or production, and never turn off certificate verification to get a provider working.

Whichever you pick, the provider's discovery document must name the same `issuer` as `OIDC_ISSUER_URL`, or sign-in answers 503 `SSO_OIDC_ISSUER_MISMATCH`.

## Migrations

```bash
docker compose exec api alembic revision --autogenerate -m "describe change"
docker compose exec api alembic upgrade head
```

`0001_initial` creates the schema from the models of its time; every later change must be an explicit, data-safe migration.

## Frontend

```bash
cd frontend && npm ci && npm run lint && npm run typecheck && npm run build
```

---
Relacionado: [[empresa]]
