# Paper Reader

Converts papers into readable HTML under `data/output/`, one directory per paper (`index.html` plus `figs/` images). Ships with a lightweight HTTP server to browse them and serve their local images.

## Layout

```
data/output/
  ├── deepseek-v4/
  │   ├── index.html
  │   └── figs/fig1.png ...
  ├── attention-is-all-you-need/index.html
  └── deepseek-ocr.html
```

## Database

Read status (read/unread) is stored in PostgreSQL, configured via `DATABASE_URL`:

```bash
export DATABASE_URL=postgresql://user:password@host:5432/paper-reader
```

The server creates the database and table automatically on startup: if the target database is missing, it connects to the `postgres` maintenance database, runs `CREATE DATABASE`, then creates the `read_status` table. No manual `createdb` needed — the role just needs `CREATEDB` privilege.

> `POSTGRES_DB` only takes effect on a Postgres container's first init with an empty volume, so it does nothing for an already-running shared instance. Auto-creation covers that case.

## Run

```bash
python3.12 serve.py                 # default http://127.0.0.1:8765
python3.12 serve.py -p 9000         # custom port
python3.12 serve.py --host 0.0.0.0  # listen on all interfaces for IP:port access
```

Open `http://127.0.0.1:8765/` for the paper list.

## Docker

Deployment files live in `deploy/` (`Dockerfile`, `docker-compose.yml`, `.env`).

```bash
cd deploy
docker compose up -d --build  # build locally and start, http://localhost:8765
docker compose logs -f        # logs
docker compose down           # stop
```

The container publishes port 8765 on the host. Open `http://<server-ip>:8765/` from another machine.

## Automatic home deployment

Pushes to `main` (or a manual run of **Build and deploy home server** in GitHub Actions) build an amd64 image on a GitHub-hosted runner and publish it privately to `ghcr.io/qqq300kuai/paper-reader`. A repository-scoped self-hosted runner with the `paper-reader-home` label then deploys that exact image digest.

The home server keeps its own `compose.yml`, `.env`, `.image.env`, and `deploy.sh` under `/data/deploy/paper-reader/`. These files preserve port 8765 and the existing external `pg-data` network. Database credentials stay on the server; registry authentication uses the job's temporary `GITHUB_TOKEN`. The deployment pulls the image before replacing the container and checks the HTTP homepage; a failed update is reported without automatic rollback. Successful updates remove unused older application images locally, then delete older GHCR versions. Only the current image is retained; application data is never cleaned by this policy.

The runner runs as the `github-runner-paper-reader` systemd user service for `phil`, with lingering enabled for startup without an interactive login. Inspect it with `systemctl --user status github-runner-paper-reader` and `journalctl --user -u github-runner-paper-reader` on the server.

The existing `deploy/docker-compose.yml` remains available for local builds and other environments. The disabled legacy workflow is retained for reference.

## Notes

- `/<paper>/` renders that directory's `index.html`
- Relative assets (e.g. `figs/fig1.png`) load correctly
- Requires `psycopg[binary]` (see `pyproject.toml`) and `DATABASE_URL`
- Stop: `Ctrl+C`, or `lsof -ti:8765 | xargs kill` when backgrounded
