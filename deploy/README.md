# Deploying JadwAI on one free server

The public demo runs on an Oracle Cloud Always Free virtual machine (Ampere A1, 4 OCPU, 24 GB memory, Ubuntu 24.04 ARM). Everything runs on that one machine:

- PostgreSQL, the API, the worker and Caddy run in Docker (`compose.yaml`).
- Ollama runs on the host with the fine-tuned `jai-candidate-v4` model.
- Caddy gets an HTTPS certificate automatically for `<ip-with-dashes>.sslip.io`, so no domain is needed.

The model runs on the CPU, so a model reply takes several minutes. Everything else is instant: forms, the built-in parser and JAI's built-in answers.

## First deployment

1. Create the instance. In the cloud console's security list, allow TCP 80 and 443. Add the public key `~/.ssh/jadwai_oracle.pub` when creating it.
2. From the Mac, copy the code, a cleaned copy of the demo database and the 150 MB v4 adapter:
   `bash deploy/push.sh <ip> --data`
   This also tries to start the site. On a fresh server it stops early, because Docker is not installed yet; that is expected.
3. On the server (`ssh -i ~/.ssh/jadwai_oracle ubuntu@<ip>`):
   - `bash ~/jadwai/deploy/server-setup.sh`: installs Docker and Ollama and opens the firewall. Log out and back in afterwards.
   - `bash ~/jadwai/deploy/build-model.sh`: downloads the base model and merges the adapter into `jai-candidate-v4` with the same steps and tool versions as on the Mac (the weights differ only by rounding on the ARM processor). This takes about 30 to 60 minutes.
   - `bash ~/jadwai/deploy/server-up.sh <ip>`: builds the images, restores the demo database, migrates, creates the restricted database roles and starts the site.

## Updates

`bash deploy/push.sh <ip>` copies the current code and rebuilds. The database on the server is kept.

## Backups

`server-up.sh` installs a cron job that runs `backup.sh` every night at 03:15 UTC. It writes a database dump to `~/backups` on the server and keeps the newest 14. To restore one, run the `pg_restore` command at the top of `backup.sh`.

## What stays private

- `deploy/.env`, `runtime.env`, `api.env` and `worker.env` hold the generated database passwords. They exist only on the server.
- `deploy/data/` holds the database copy. It is git-ignored.
- The API and worker connect with least-privilege roles. Only the one-off `migrate` and `provision` jobs use the owner role.
- Ollama listens only to the Docker networks; the firewall blocks it from the internet.

## Tally (attendance system) connection

JadwAI can send the published teaching timetable to Tally as its "planner" (see `backend/app/tally.py`). It is switched off until the API has these three settings in `deploy/tally.env` on the server (a file of its own, because `server-up.sh` rewrites `api.env`):

- `JADWAI_TALLY_BASE_URL`: Tally's API address, ending in `/api`
- `JADWAI_TALLY_PARTNER_ID` and `JADWAI_TALLY_PARTNER_SECRET`: the partner credentials Tally issued

The credentials are kept locally in the git-ignored `data-entry/tally-partner.env`. Never commit them or print them. Tally's administrator starts the connection, which redirects to `https://<site>/connect/tally`. To try the flow without the real Tally, run `backend/.venv/bin/python scripts/fake_tally_server.py` and point the API at `http://127.0.0.1:8099/api` with partner `partner-1` and secret `s3cret`.
