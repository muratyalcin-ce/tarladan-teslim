# Tarladan Teslim

Our project for BMT315 - Software Engineering.

This is a full stack application/project with the purpose of bringing the producers and consumers of agricultural products into a common platform.
Our objective is to cut the middleman, increasing revenue for the seller and reducing price for the buyer.

## Stack

- **Backend:** FastAPI (Python 3.13)
- **Frontend:** Jinja2 templates, htmx 2.0.11 (vendored)
- **Database:** PostgreSQL 18.6 (Compose service, connection layer configured)
- **Packaging:** [uv](https://docs.astral.sh/uv/) with a committed lockfile
- **Deployment:** Docker / Docker Compose

## Layout

```
app/
  config.py            settings loaded from the environment
  db.py                async database engine and sessions
  main.py              routes and app setup
  templates/           Jinja2 templates
  static/              CSS and vendored htmx
nginx/
  Dockerfile           nginx image
  conf.d/default.conf  reverse proxy config
Dockerfile             multi-stage app image
docker-compose.yml     app + nginx + postgres compose setup
.env.example           environment template
pyproject.toml         dependencies
uv.lock                locked versions
```

## Run locally with uv

Requires Python 3.13, [uv](https://docs.astral.sh/uv/getting-started/installation/),
and a running PostgreSQL instance.

```bash
cp .env.example .env
# For host-side runs, change DATABASE_URL to use localhost:5433 instead of db:5432.
docker compose up -d db
uv sync
uv run uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. The `.env` file is gitignored.

## Run with Docker

```bash
cp .env.example .env
# Edit .env and set a non-placeholder POSTGRES_PASSWORD.
docker compose up --build
```

Open <http://127.0.0.1:8080>. nginx is the only published service and proxies
requests to the app over the Compose network. The app's port `8000` is not
published to the host. The images contain the application code, so no bind
mounts are required.

## Database

PostgreSQL runs as the `db` Compose service using the official
`postgres:18.6-alpine` image. There is no custom database image: configuration
is environment variables plus a named volume.

- The data volume is mounted at `/var/lib/postgresql`. PostgreSQL 18 stores its
  cluster under `/var/lib/postgresql/18/docker`, and the volume covers the whole
  parent directory.
- Port `5433` (configurable with `POSTGRES_PORT`) is published on `127.0.0.1`
  only, for host tools such as `psql`. It is not reachable from outside the
  machine.
- The app connects with `DATABASE_URL` (async SQLAlchemy + psycopg). The engine
  opens connections lazily, so the app can start while the database is
  unavailable.
- There is no schema yet. No tables are created at startup; models and schema
  changes are a later increment.
- `POSTGRES_*` values only take effect when the data volume is first
  initialized. Changing them afterwards requires altering the role/database or
  recreating the volume.

Useful commands:

```bash
docker compose logs -f db
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dt"'
curl localhost:8080/readyz
```

`/healthz` is a liveness check with no database dependency. `/readyz` runs
`SELECT 1` and returns 503 when the database is unreachable.

The data volume survives `docker compose down`. Running
`docker compose down -v` deletes it and everything in it.

For production, prefer a managed PostgreSQL service. If the database is
self-hosted, automated backups and tested restores are mandatory; a Docker
volume alone is not a backup.

## nginx

The proxy listens on `8080` locally and forwards dynamic requests to
`web:8000`. Its config is baked into the image from
`nginx/conf.d/default.conf`.

Requests under `/static/` are served by nginx directly from files baked into
the nginx image, with a one-hour cache lifetime. The app keeps its own
`/static` mount so running Uvicorn directly still works, but in Compose nginx
handles those requests first. Responses are gzipped.

Useful commands:

```bash
docker compose exec nginx nginx -t     # validate the config
docker compose exec nginx nginx -T     # dump the merged config
docker compose logs -f nginx           # access and error logs
```

After editing the config or files under `app/static/`, rebuild the service:

```bash
docker compose up -d --build nginx
```

Uvicorn trusts the forwarded headers because the `web` service sets
`FORWARDED_ALLOW_IPS=*`. That is safe only while port `8000` stays unpublished,
which is the case in Compose.

## Endpoints

| Path            | Description                                       |
|-----------------|---------------------------------------------------|
| `/`             | HTML page with the htmx hello form                |
| `/hello`        | HTML fragment returned to htmx (`?name=...`)      |
| `/healthz`      | JSON liveness check used by the app image         |
| `/readyz`       | JSON readiness check, including the database      |
| `/nginx-health` | Plain-text health check used by the nginx image   |

## ARM64 / Oracle Ampere A1

The images must match the target architecture. `python:3.13-slim`, the uv
image, `nginx:1.30.6-alpine` and `postgres:18.6-alpine` are multi-arch, and all
pinned Python dependencies (including `psycopg-binary`) ship ARM64 wheels.

- **Building on the target machine:** `docker compose up --build` builds for the
  host architecture (arm64 on Ampere) automatically.
- **Building on x86 for an ARM host:** use Buildx, which runs the build under
  emulation and is noticeably slower:

  ```bash
  docker buildx build --platform linux/arm64 \
    -t tarladan-teslim-web:dev .
  docker buildx build --platform linux/arm64 \
    -f nginx/Dockerfile -t tarladan-teslim-nginx:dev .
  ```

## Our plans for the future

- Database models and schema
- HTTPS and deployment
