# Snag — Docker deployment

Run Snag in Docker. The image is Alpine-based with Python 3 in a virtualenv,
plus yt-dlp and ffmpeg. The app runs under Gunicorn. The host needs only
Docker and Docker Compose v2.

## Workflow

```bash
docker build -t snag .                          # 1. build the image (from project root)
docker compose -f docker/docker-compose.yml up -d   # 2. deploy
```

Then open **http://localhost:8000**.

## Files

| File | Location | Purpose |
|------|----------|---------|
| `Dockerfile` | project root | Builds the `snag` image (Alpine + venv + yt-dlp + ffmpeg) |
| `.dockerignore` | project root | Keeps local artifacts out of the build |
| `docker-compose.yml` | `docker/` | Deploys the image with data and config volumes |

---

## Build

From the project root (the folder containing `snag.py`):

```bash
docker build -t snag .
```

## Deploy with Compose

```bash
docker compose -f docker/docker-compose.yml up -d   # start
docker compose -f docker/docker-compose.yml logs -f # follow logs
docker compose -f docker/docker-compose.yml down    # stop; volumes kept
```

:::note
Compose uses the `snag:latest` image. After rebuilding, run `down` then
`up -d` to pick up changes.
:::

## Download location

Downloads are written to `DOWNLOAD_DIR` (default `/data` in the image).
Compose mounts the named volume `snag-data` there, so downloads persist. To
use a host folder instead, edit the compose file:

```yaml
volumes:
  - ./downloads:/data
```

With plain Docker, mount any host directory:

```bash
docker run -d --name snag -p 8000:8000 \
  -v /mnt/big-disk/snag:/data -v snag-config:/config snag
```

## Authentication

**Option A — first-visit setup.** Start the container, open the UI, and the
first visit shows a create-account page. Credentials are stored in
`/config/snag.db` on the `snag-config` volume — separate from downloads, so
they never appear in the file list — and survive restarts and rebuilds.

**Option B — environment variables.** Uncomment the auth lines in
`docker-compose.yml`:

```yaml
environment:
  SNAG_USER: admin
  SNAG_PASSWORD: your-strong-password
```

Or pass them with `docker run -e SNAG_USER=... -e SNAG_PASSWORD=...`. When
both are set they override any in-browser account.

**Reset:** remove the volume (`docker volume rm docker_snag-config`) or the
database file (`docker exec snag rm /config/snag.db`), then reopen the UI.

Security: PBKDF2-SHA256 password hashing (200k iterations, per-user salt),
`HttpOnly` + `SameSite=Lax` session cookies, auto-generated signing key
persisted in the database, and an unauthenticated `/health` for the container
health check.

## Environment variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `DOWNLOAD_DIR` | `/data` | Where finished files are saved |
| `SNAG_CONFIG_DIR` | `/config` | Where the SQLite database lives |
| `GUNICORN_WORKERS` | `1` | **Must stay 1** — job state is in process memory |
| `SNAG_USER` / `SNAG_PASSWORD` | unset | Set both to enable env-based auth |
| `SNAG_SECRET` | auto | Session signing key, persisted in the database |

## Health check

The image checks `GET /health` every 30 seconds:

```bash
docker ps --filter name=snag --format '{{.Names}} {{.Status}}'
curl http://localhost:8000/health
```

## Notes

- The container runs as a non-root user (`snag`).
- Python packages live in `/opt/venv` (on `PATH`); the system Python stays clean.
- Failed downloads show the real yt-dlp error message in the UI.