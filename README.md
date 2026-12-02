# Torque Digital

Company site for [torquedigital.co.za](https://torquedigital.co.za). This repository is a Django stack with the same Docker Compose and deploy layout as urbanlegendmakers.com.

The rollout / AI orchestration tool is not in this scaffold. This tree ships a placeholder home page only.

## Stack

- **Django 4.2** (project package: `torque_project`) behind **uvicorn** (port 8000) and **daphne** (port 8001)
- **Redis 7** for Channels
- **Postgres 15** with a named volume
- **Adminer** for database inspection
- Deploy via GitHub Actions (`appleboy/ssh-action`) on push to `main` or `dev`

## Local run

1. Copy `.env.example` to `.env` and fill in every value. Never commit `.env`.

   Suggested local ports (chosen so they should not clash with urbanlegendmakers.com on the same machine; confirm before using them on the server):

   | Variable | Suggested value |
   | --- | --- |
   | `PORT_WEB` | `8010` |
   | `PORT_ASGI` | `8011` |
   | `PORT_ADMINER` | `8110` |

   Set `SITE_URL=http://localhost:8010`, `DEBUG=1`, and a `DATABASE_URL` that matches `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB` (the db hostname inside Compose is `db`).

2. Start the stack:

   ```bash
   docker compose up --build
   ```

3. In another terminal, run migrations:

   ```bash
   docker compose run --rm web python manage.py migrate
   ```

4. Open [http://localhost:8010](http://localhost:8010) (or whichever `PORT_WEB` you set). Adminer is on `PORT_ADMINER`.

The server `.env` is created by hand on the host. It is not deployed or committed.

`docker-compose.yml` loads `.env` when that file is present (`required: false`), so checks like `docker compose --env-file /tmp/you.env config` work without writing a repo `.env`. Day-to-day use is still a hand-created `.env`.

## Deploy

Pushes use `.github/workflows/deploy.yml`. The workflow SSHes in with `secrets.SFTP_PASSWORD` and does not store passwords in the repo.

| Branch | Server path | Compose project |
| --- | --- | --- |
| `main` | `/home/devsys/torquedigital.co.za` | `td_main` |
| `dev` | `/home/devsys/dev.torquedigital.co.za` | `td_dev` |

Each deploy builds `web`, runs `python manage.py migrate`, then `up -d`.

Suggested host ports on the shared server (keep these out of the way of the urbanlegendmakers.com `ulm_main` / `ulm_dev` projects):

- **td_main:** `PORT_WEB=8010`, `PORT_ASGI=8011`, `PORT_ADMINER=8110`
- **td_dev:** `PORT_WEB=8020`, `PORT_ASGI=8021`, `PORT_ADMINER=8120`

Create the checkout, the hand-made `.env`, and DNS / nginx in front of the app before the first deploy.


## Accounts and the first admin

Every new user gets a `ClientProfile` automatically (on sign-up and when you create a user in Django, including a superuser). Clients can view and edit only their own profile at `/profile/`.

Administrators — users with `is_staff` set, or members of the `Admin` group — can open the in-app **Clients** section at `/clients/` (search the list, then open `/clients/<id>/` to view or edit any profile). The Clients navbar link is shown only to admins. Non-admins receive a 403 if they try those URLs. Django admin at `/admin/` also lists client profiles.

Create the first admin after the stack is running:

```bash
docker compose exec web python manage.py createsuperuser
```

Then log in at `/login/`. Forgotten-password links go to `/password-reset/`; signed-in users can change a password at `/password-change/`. Locally, reset emails are printed in the web container logs (console backend). On the server, set the `EMAIL_*` variables in `.env`. Run the permission tests with:

```bash
docker compose exec web python manage.py test accounts
```

## Database backups

`backup_db.sh` dumps Postgres from the running `db` service. It reads `POSTGRES_USER` and `POSTGRES_DB` from the environment (or `.env`) and never prints passwords.

```bash
./backup_db.sh
# or, on the server:
COMPOSE_PROJECT=td_main ./backup_db.sh
```

Backups land in `./backups/` (gitignored) unless you set `BACKUP_DIR`.
