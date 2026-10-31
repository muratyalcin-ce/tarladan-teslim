# Tarladan Teslim

Our project for BMT315 - Software Engineering.

This is a full stack application/project with the purpose of bringing the producers and consumers of agricultural products into a common platform.
Our objective is to cut the middleman, increasing revenue for the seller and reducing price for the buyer.

## Stack

- **Backend:** FastAPI (Python 3.13)
- **Frontend:** Jinja2 templates, htmx 2.0.11 (vendored)
- **Packaging:** [uv](https://docs.astral.sh/uv/) with a committed lockfile
- **Deployment:** Docker / Docker Compose

## Layout

```
app/
  main.py              routes and app setup
  templates/           Jinja2 templates
  static/              CSS and vendored htmx
nginx/
  Dockerfile           nginx image
  conf.d/default.conf  reverse proxy config
Dockerfile             multi-stage app image
docker-compose.yml     app + nginx compose setup
pyproject.toml         dependencies
uv.lock                locked versions
```

## Run locally with uv

Requires Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
uv sync
uv run uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>.

## Run with Docker

```bash
docker compose up --build
```

Open <http://127.0.0.1:8080>. nginx is the only published service and proxies
requests to the app over the Compose network. The app's port `8000` is not
published to the host. The images contain the application code, so no bind
mounts are required.

Or without Compose (app only, bypassing nginx):

```bash
docker build -t tarladan-teslim-web:dev .
docker run --rm -p 8000:8000 tarladan-teslim-web:dev
```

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
| `/healthz`      | JSON health check used by the app image           |
| `/nginx-health` | Plain-text health check used by the nginx image   |

## ARM64 / Oracle Ampere A1

The images must match the target architecture. `python:3.13-slim`, the uv
image and `nginx:1.30.6-alpine` are multi-arch, and all pinned Python
dependencies ship ARM64 wheels.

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

- PostgreSQL setup (separate image)
- HTTPS and deployment
