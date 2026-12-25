# Spec: Docker deployment

## Goal
Run the web app in Docker on the owner's Windows 11 laptop so 1-3 trial restaurants can use it over the internet, with the frontend and backend as separate images that can be updated independently. Add the protections it needs before going online: https-only login cookies, a sign-up limit and automatic daily backups. The same files must later run on a rented Linux server.

## Interface Contract

### Services and images

| Service | Image | Job | Started |
|---|---|---|---|
| `frontend` | `review-insights-frontend`, built from `frontend/Dockerfile` | Caddy: serves the built pages and passes `/api` to the backend | always |
| `backend` | `review-insights-backend`, built from `Dockerfile` | The Python API. One process, one container. | always |
| `backup` | the backend image, different command | Daily copy of the database | always |
| `tunnel` | `cloudflare/cloudflared`, pinned to a version tag | Permanent web address | profile `online` |
| `tunnel-trial` | same as `tunnel` | Temporary random web address, no domain needed | profile `trial` |

Admin pages stay inside the frontend, and SQLite stays a file on a volume. Neither gets an image.

**`compose.yaml`** (project root)
- Only `frontend` publishes a port: `127.0.0.1:${APP_PORT:-8000}` to container port 8080. `backend`, `backup` and both tunnels publish none.
- Named volume `app-data` is mounted at `/data` in `backend` and `backup` only. The database is `/data/app.db`.
- `${BACKUP_DIR:-./backups}` on the computer is mounted at `/backups` in `backup` only.
- Every service has `restart: unless-stopped` and log rotation (`json-file`, `max-size: 10m`, `max-file: 3`).
- `ANTHROPIC_API_KEY` is passed to `backend` only, and is required: with it missing or empty, `docker compose config` and `up` fail with a message naming it.
- `TUNNEL_TOKEN` is passed to `tunnel` only. It must not be needed when the `online` profile is off.
- `backend` has a health check on `GET /api/health`. `frontend` does not require the backend to be healthy in order to run.
- `tunnel` runs `tunnel run`. `tunnel-trial` runs `tunnel --url http://frontend:8080`. Both send traffic to `frontend`, never to `backend`.

**`Dockerfile`** (backend): Python 3.12 slim, installs the package without dev extras, runs as a non-root user that can write to `/data`, contains no Node.js and no frontend files. Default command: `python -m review_insights.web --host 0.0.0.0 --port 8000 --db /data/app.db --secure-cookies`.

**`frontend/Dockerfile`**: stage 1 is Node 24 with `npm ci` and `npm run build`. Stage 2 is Caddy 2 with only the built files and the Caddyfile, running as a non-root user on port 8080. It contains no `node_modules` and no source files.

**Build contexts**: the backend builds from the project root, the frontend from `frontend/`. A change in only one must not change the other image's ID when both are rebuilt.

**`.dockerignore`** (root) and **`frontend/.dockerignore`**: keep `.env`, `.git`, `.claude`, `data/`, `backups/`, `.venv`, `node_modules`, `frontend/dist`, `report.html`, `restaurant-messages.html` and tests out of both images.

**`.env.example`** (committed): `ANTHROPIC_API_KEY=`, `TUNNEL_TOKEN=`, `BACKUP_DIR=./backups`, `APP_PORT=8000`, each with a one-line comment and no real values. `.gitignore` gains `.env` and `backups/`.

### Frontend server (`frontend/Caddyfile`)
- `/api` and `/api/*`: passed to `http://backend:8000` with method, path, query, body, cookies and response headers unchanged. The backend's name is looked up again after it is recreated, so a backend update never needs a frontend restart.
- Backend unreachable: status 503, `Content-Type: application/json`, body `{"error": "The app is restarting. Try again in a minute."}`.
- `/assets/*`: the file with `Cache-Control: public, max-age=31536000, immutable`, or a 404 when it does not exist (never the page).
- Any other path: the matching file if there is one, otherwise `index.html` with status 200. `index.html` has `Cache-Control: no-cache`.
- Request bodies above 20 MB are refused with 413. Smaller ones reach the backend, so its own "File too large (max 5 MB)." message still works.
- Caddy's admin endpoint and automatic https are off (Cloudflare provides https).

### Backend command line (`python -m review_insights.web`)
Existing options and defaults are unchanged. New:
- `--host TEXT`, default `127.0.0.1`.
- `--secure-cookies`, off by default. When given, the login and logout cookies carry `Secure`, through the existing `create_app(secure_cookies=True)`.

### Sign-up limit (`POST /api/auth/signup`)
- A request is refused when either is true: **20 or more** owner accounts have `created_at` within the last 3600 seconds, or **50 or more** owners have status `pending`. An account exactly 3600 seconds old no longer counts.
- Counted from the `users` table, so it survives a restart. Admin accounts never count. A rejected owner who applies again counts at the new time.
- Refusal: status 429, `{"error": "Too many sign-up requests right now. Try again later."}`, no account created or changed.
- Order of checks: invalid fields (400), then the limit (429), then an existing email (409). A refused request does no password hashing. The limit is checked again inside the write transaction, so simultaneous requests cannot pass it.
- The sign-up form shows the message in its existing error area and keeps what was typed.

### Backup command (`python -m review_insights.web.backup`, new)
- `once --db PATH --to DIR [--keep N]`: makes one backup. `N` is 1-365, default 14. Prints the file path, exits 0.
- `loop --db PATH --to DIR [--keep N] [--every-hours H]`: `H` is 1-168, default 24. Checks at start and then every 10 minutes. Makes a backup when there is none or the newest is at least `H` hours old. A failure is printed to stderr and tried again at the next check; it never ends the loop. A missing database is treated as a failure.
- `restore FILE --db PATH`: replaces the database with `FILE`.
- **File names:** `app-YYYYMMDD-HHMMSS.db` in UTC. Age is read from the name.
- **How:** SQLite's online backup, safe while the app is writing. Written under a temporary name in `DIR`, checked with `PRAGMA integrity_check`, then renamed. A failed run leaves no `app-*.db` file and no temporary file. `DIR` is created if missing.
- **Cleanup:** only after a successful backup, only files with exactly the name pattern, keeping the newest `N`. Nothing else in `DIR` is touched.
- **Restore safety:** `FILE` may have any name. It must pass the integrity check and contain a `users` table. The current database, if any, is kept beside it as `<name>.before-restore-YYYYMMDD-HHMMSS`, together with any `-journal`, `-wal` or `-shm` files, so none of them can apply to the restored one. `FILE` is not modified.
- **Errors:** bad arguments, a missing or unreadable database, or an invalid restore file print one plain line to stderr and exit 2. The current database is unchanged.
- For tests, importable from `review_insights.web.backup`: `make_backup(db, directory, *, keep=14, now=None) -> Path`, `backup_due(directory, *, every_hours=24, now=None) -> bool`, `restore_backup(file, db, *, now=None) -> None` and `BackupError`. `now` is a Unix time in seconds. `main(argv=None) -> int`.

### Guide (`docs/laptop-setup.md`)
Plain-language steps for Windows 11: install Docker Desktop and set it to open at sign-in, get the code, fill in `.env`, start, create the admin, bring the existing Mac database across with `restore`, trial address and permanent address, choose a backup folder, test a restore, update only the frontend or only the backend, weekly Windows updates, and what to do when it is offline. It says to set a Claude spending cap, that backups contain owners' emails and customer reviews, and that Docker Desktop needs someone signed in. README gains a short section that links to it.

### Test command
- `.venv/bin/python -m pytest tests/ -q` and `cd frontend && npm test`
- Real containers: `RUN_DOCKER_TESTS=1 .venv/bin/python -m pytest tests/test_docker_live.py -q`. Without the variable these are skipped, with the reason shown. They use their own project name, port, volume and temporary folders, a fake API key, and make no Claude call. They remove only what they created.

### File layout
- **Developer:** `Dockerfile`, `.dockerignore`, `compose.yaml`, `.env.example`, `.gitignore`, `docs/`, `README.md`, `pyproject.toml`, `src/review_insights/`, `frontend/Dockerfile`, `frontend/.dockerignore`, `frontend/Caddyfile`, `frontend/src/`
- **Tester:** `tests/`, `frontend/tests/`

## Acceptance Criteria

### Correct behavior (clearly right)
- AC-1: `docker compose up -d --build` with a filled-in `.env` starts `frontend`, `backend` and `backup`, and no tunnel. `GET http://127.0.0.1:<port>/api/health` returns 200 `{"status": "ok"}`.
- AC-2: `/` returns the page, its script loads as JavaScript, and `/some/page` also returns the page with 200.
- AC-3: Sign-up, admin approval, login, `GET /api/auth/me` and logout all work through the frontend's port.
- AC-4: The login and logout cookies include `Secure` with `--secure-cookies`, and do not without it.
- AC-5: Recreating only `frontend` leaves the `backend` container's ID and start time unchanged. Recreating only `backend` leaves `frontend` unchanged, and `/api/health` works again through it within 30 seconds.
- AC-6: Changing one file in `frontend/src/` and rebuilding both images changes only the frontend image ID. Changing one file in `src/` changes only the backend image ID.
- AC-7: Accounts and reports are still there after `docker compose down` and `up`.
- AC-8: `once` creates a file that opens as a database with the same rows in every table as the original.
- AC-9: `loop` makes a backup at start when there is none, and none when the newest is less than `H` hours old.
- AC-10: `restore` followed by a start shows the accounts and reports from the backup, and the previous database is kept beside it.
- AC-11: `--profile trial` adds only `tunnel-trial`, and `--profile online` adds only `tunnel` (checked from the resolved configuration, with no connection to Cloudflare).

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-12: With no `ANTHROPIC_API_KEY`, or an empty one, `docker compose config` fails and names it.
- AC-13: The 21st valid sign-up within an hour returns 429 with the exact message and adds no account.
- AC-14: With 50 owners pending, all older than an hour, a sign-up returns 429. After one is approved or rejected, the next succeeds.
- AC-15: At the limit, invalid fields still return 400, and an email that already exists returns 429.
- AC-16: With the backend stopped, `/api/health` through the frontend returns the 503 JSON message, and `/` still returns the page.
- AC-17: `restore` with a missing file, a text file, a damaged database or a database without `users` exits 2 and leaves the current database byte-for-byte unchanged.
- AC-18: `once` with a missing database exits 2, creates no database at that path and leaves no file in `DIR`. A failed backup deletes no older one.
- AC-19: `--keep 0`, `--keep 366`, `--every-hours 0` and `--every-hours 169` exit 2.
- AC-20: `/assets/missing.js` returns 404.
- AC-21: No port except the frontend's is published, and that one only on `127.0.0.1`.
- AC-22: `docker inspect` shows the API key in `backend` only. Neither image contains `.env`, `data/`, `.git` or tests, and both run as a non-root user.

### Edge cases
- AC-23: Limits, just inside and outside: with 19 sign-ups in the last hour the next succeeds, with 20 it is refused. With 49 pending it succeeds, with 50 it is refused. An account 3599 seconds old counts, one 3600 seconds old does not.
- AC-24: With 19 sign-ups in the last hour, 5 simultaneous ones with different emails give exactly one 201 and four 429.
- AC-25: Admin accounts created within the hour do not count.
- AC-26: With `--keep 14` and 14 backups, a new one leaves the 14 newest. `notes.txt`, `app-old.db` and `app-20260101-000000.db.copy` in the folder are untouched.
- AC-27: `--keep 1` leaves only the new backup. `--every-hours 24` with the newest 23 h 59 min old is not due, and at 24 h it is.
- AC-28: Backups made while another connection keeps writing all pass the integrity check.
- AC-29: Restoring when no database exists yet works. A leftover `app.db-journal` next to the old database does not affect the restored one.
- AC-30: A 6 MB upload through the frontend gives the backend's own 400 message. A 21 MB upload gives 413.
- AC-31: Without new options, `python -m review_insights.web` behaves as before: `127.0.0.1`, port 8000, no `Secure`, and it serves `frontend/dist` itself.
- AC-32: A folder path with spaces works as `BACKUP_DIR`.

## Out of scope
- PostgreSQL, Redis, a report queue, several backend copies and Kubernetes. One report at a time stays.
- Publishing images to a registry or automatic deployment. The laptop builds its own images.
- Creating the Cloudflare account, domain, Claude spending cap or cloud backup folder. The user does these, following the guide.
- Encrypting backups, uploading them to a cloud service directly, or showing backup status in the app.
- Email notifications, captcha, and login limits by network address. Someone who knows an email can still lock that account out for 15 minutes with wrong passwords.
- A limit on reply drafts, which also cost Claude credit. The Claude spending cap covers this for now.
- The new dashboard design.

## Clarifications
1. 20 MB means 20 MiB (20,971,520 bytes). A body sent without a length and without a login may be answered by the backend (401) instead of 413.
2. The kept database is named after the file, for example `app.db.before-restore-20261225-101500`, in UTC. Its `-journal`, `-wal` and `-shm` files keep their ending after that name. A second restore within the same second is refused.
3. AC-6 is about changes that alter the built app. A comment in `frontend/src/` is removed by the build, so it may leave the image ID the same.
4. On the very first start, `backup` may check before the backend has created the database. That counts as a failed check, so the first backup may come 10 minutes later.
5. Cleanup never deletes the backup just made, even if other files carry later dates.
6. **Cleanup problems are not backup failures.** Once the new backup is written and checked, an old file that cannot be deleted prints one plain warning line to stderr and is skipped. The other old files are still cleaned up, `make_backup` returns the new path, and `once` prints it and exits 0. The skipped file is tried again at the next cleanup.
7. **`loop` never backs up an app with no accounts.** When the `users` table is missing or has no rows, the check makes no backup, deletes nothing and prints nothing to stderr. This stops a freshly installed, empty app from pushing out good backups in the same folder. `once` and `make_backup` are unaffected.
8. The guide includes recovering onto a new laptop from the backup folder, restoring before creating any account, and gives each alternative start command in its own block.
