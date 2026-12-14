---
title: Docker
sidebar_position: 4
---

# Docker

Everything about running Snag in Docker: what is inside the image, how to
build and run it, how to configure it, and how to persist data. For the quick
start, jump to [Run it](#run-it); the rest covers understanding and
customizing the setup.

## Inside the image

The `Dockerfile` builds from **Alpine** (latest). Each layer, in order:

1. **System packages** — `python3`, `ffmpeg`, `curl`, `ca-certificates`,
   `libcrypto3`, `shadow`. ffmpeg is the critical one: yt-dlp needs it to
   merge video and audio, convert audio, and embed metadata.
2. **Python virtualenv** at `/opt/venv` — Flask, gunicorn, and yt-dlp are
   installed here; the venv's `bin/` is on `PATH`, so `python`, `gunicorn`,
   and `yt-dlp` resolve without full paths.
3. **Application code** — `snag.py`, `gunicorn.conf.py`,
   `docker-entrypoint.sh`, `frontend/`, and the `yt_summarize/` pipeline
   scripts, copied into `/app`.
4. **Runtime defaults** — `DOWNLOAD_DIR=/data`, `SNAG_CONFIG_DIR=/config`,
   `GUNICORN_WORKERS=1`, `PORT=8000`.
5. **Non-root user** — the process runs as a dedicated `snag` user; `/data`,
   `/config`, and `/app` are owned by it.
6. **Health check** — `curl http://localhost:8000/health` every 30 seconds.
7. **Command** — `gunicorn -c gunicorn.conf.py snag:app`.

The practical upshot: **the host needs neither Python, yt-dlp, nor ffmpeg.**

## Environment variables

Every setting is an environment variable, set with `-e` (plain Docker) or the
`environment:` block (Compose).

| Variable | Default in image | Purpose |
|----------|------------------|---------|
| `DOWNLOAD_DIR` | `/data` | Where finished files are saved; point at a mounted volume |
| `SNAG_CONFIG_DIR` | `/config` | Where the SQLite database (`snag.db`) lives; point at a mounted volume |
| `GUNICORN_WORKERS` | `1` | Worker count — **must stay 1** (see below) |
| `PORT` | `8000` | Port Gunicorn listens on inside the container |
| `SNAG_USER` | unset | Login username; set with `SNAG_PASSWORD` to enable env auth |
| `SNAG_PASSWORD` | unset | Login password |
| `SNAG_SECRET` | auto-generated | Session signing key; generated on first start and stored in the database if unset |

### The single-worker rule

Snag keeps running jobs in a dictionary in process memory. With two or more
workers, a `/api/status/<id>` request can land on a worker that never saw the
job — returning 404 and freezing the progress bar. **Leave
`GUNICORN_WORKERS=1`**; concurrency comes from Gunicorn's threads.

## Authentication

### Option A — first-visit setup (no configuration)

Start the container without auth variables. The first browser visit redirects
to a **create account** page. Credentials are stored in `/config/snag.db` and
persist across restarts and image updates as long as the config volume is
kept. This is the zero-config path.

### Option B — fixed credentials via environment variables

Set both `SNAG_USER` and `SNAG_PASSWORD` to bake credentials in at deploy
time. When both are present they **override** any in-browser account; the
setup page is skipped.

```bash
docker run -d --name snag -p 8000:8000 \
  -e SNAG_USER=admin -e SNAG_PASSWORD=your-strong-password \
  -v snag-data:/data -v snag-config:/config snag
```

Passwords are hashed with PBKDF2-SHA256 (200,000 iterations, per-user salt);
session cookies are `HttpOnly` + `SameSite=Lax` with a 7-day lifetime.
`/health` is always open so the container health check works.

### Resetting credentials

From the UI: **History** → **reset credentials**. Or from the command line:

```bash
docker volume rm <compose-prefix>_snag-config   # wipe the auth database
# or, inside a running container:
docker exec snag rm /config/snag.db
```

Reopen the browser; the create-account page appears again.

## Run it

### Pre-built image

```bash
docker pull ghcr.io/drbiobit/snag:latest
docker run -d --name snag -p 8000:8000 \
  -v snag-data:/data -v snag-config:/config \
  ghcr.io/drbiobit/snag:latest
```

- `-p 8000:8000` maps container port 8000 to the host; change the left side
  to remap (e.g. `-p 9000:8000`).
- `snag-data` is the downloads volume; `snag-config` holds the auth database.

Open **http://localhost:8000**.

### Build from source

```bash
docker build -t snag .          # from the project root
docker run -d --name snag -p 8000:8000 \
  -v snag-data:/data -v snag-config:/config snag
```

### Docker Compose

The recommended approach — the compose file declares the port, volumes,
environment, restart policy, and health check in one place:

```bash
docker compose -f docker/docker-compose.yml up -d
docker compose -f docker/docker-compose.yml logs -f
docker compose -f docker/docker-compose.yml down    # stop; data kept
```

```yaml
services:
  snag:
    image: snag:latest
    container_name: snag
    ports:
      - "8000:8000"
    environment:
      DOWNLOAD_DIR: /data
      SNAG_CONFIG_DIR: /config
      GUNICORN_WORKERS: "1"
      # SNAG_USER: admin            # uncomment + set to use env auth
      # SNAG_PASSWORD: change-me
    volumes:
      - snag-data:/data
      - snag-config:/config
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://localhost:8000/health"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s
volumes:
  snag-data:
  snag-config:
```

### Using a `.env` file

Keep secrets out of the compose file: copy `.env.example` to `.env`, fill it
in, and reference the variables with `${VAR}` syntax (or export them before
`docker compose up`). The `.env` file is git-ignored.

## Persisting data

Two things must survive restarts and updates:

- **Downloads** — everything in `DOWNLOAD_DIR` (`/data`).
- **Auth database** — `snag.db` in `SNAG_CONFIG_DIR` (`/config`):
  credentials, session secret, and download history.

Mount options:

- **Named volumes** (`-v snag-data:/data -v snag-config:/config`) — Docker
  manages them; they survive `down`/`up` and rebuilds. The compose default.
- **Bind mounts** (`-v /host/path:/data`) — files live in a visible host
  folder; handy for backups and direct access.

Without a volume, data lives in the container's writable layer and is **lost
when the container is removed**.

## Health check and monitoring

```bash
docker ps --filter name=snag --format '{{.Names}} {{.Status}}'
curl http://localhost:8000/health
# {"status":"ok","app":"snag","active_jobs":0,"uptime_seconds":...}
```

`active_jobs` reports how many downloads are running — useful for dashboards
and alerts.

## Updating

```bash
docker pull ghcr.io/drbiobit/snag:latest
docker compose -f docker/docker-compose.yml down
docker compose -f docker/docker-compose.yml up -d
```

Downloads and credentials survive because they live in volumes, not the image.

## Reverse proxy

For a public HTTPS URL, put Caddy or Nginx in front and proxy to
`localhost:8000`. Caddy handles TLS automatically:

```
snag.example.com {
    reverse_proxy localhost:8000
}
```

The proxy can also run as a second service in the same Compose file.

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| Container starts, health check fails | Check `docker compose … logs`; usually a wrong port or a boot crash |
| Downloads disappear after restart | No volume mounted — add `-v snag-data:/data` |
| Credentials disappear after restart | Config volume not mounted — add `-v snag-config:/config` |
| Progress bar freezes / status 404 | `GUNICORN_WORKERS` > 1 — set it to `1` |
| "yt-dlp not found" in container | Should not happen with the official image; in a custom build, ensure the Dockerfile installs yt-dlp into the venv |
| Port conflict | Change the host side of `-p <host>:8000` |