# Installing SWARAJ DISHA on a server

Works on any Linux server with Docker, at ESDS or anywhere else. One command starts four parts:

| Part | What it does |
|---|---|
| `web` | The only part people can reach. Serves the pages, handles HTTPS and passes requests to the app |
| `app` | The application |
| `db` | PostgreSQL. Cannot be reached from outside |
| `backup` | Makes a backup every day and proves each one by restoring it into a test database |

## Try it on one computer

```sh
cd deploy
sh make-secrets.sh
docker compose up -d --build --wait
```

Open https://localhost. The browser warns about the certificate, because it was made on this computer. There is no sign-in, so only this computer can connect.

## Real use

1. Point the web address, for example `disha.example.com`, at the server. Open ports 80 and 443 only.
2. Register the app at your login provider with the redirect address `https://disha.example.com/api/auth/callback`. Create the four role groups.
3. In `deploy/.env`, set `APP_URL`, `LISTEN_ON=0.0.0.0`, `AUTH_MODE=oidc` and the `OIDC_` values.
4. Put the provider's secret in `deploy/secrets/oidc_client_secret`.
5. Set `BACKUP_FOLDER` to a folder on **another machine or disk**, encrypted, and writable by user `10001`. A backup on the same disk is lost with it.
6. Run `docker compose up -d --build --wait`.

The app refuses to start with unsafe settings, such as no sign-in on a public address.

Start with an empty system. Do not reuse the trial: its sample briefs stay in its database. To remove a trial and **all its data**, run `docker compose down -v` before step 6.

**Secrets:** each one is a file in `deploy/secrets`, read by the app at startup. A secret store such as Vault can write the same files. Keep a safe copy of the two database passwords. Changing the files later does not change the passwords inside PostgreSQL.

**Certificate:** for a public address, one is fetched and renewed automatically. To use your own, see `TLS_SETTING` in `example.env`.

**Load balancer:** if one stands in front, set `TRUSTED_PROXIES` to its address range. Otherwise all visitors count as one and reach the request limit together.

## Updating

```sh
docker compose exec backup backup now
git pull
docker compose up -d --build --wait
```

Database changes are applied when the app starts. To go back to an older release after a database change, also restore the backup.

## Backups

```sh
docker compose exec backup backup list
docker compose stop app
docker compose run --rm restore 20261224-194612
docker compose start app
```

A restore keeps the replaced database under the name it prints. After checking that all is well, remove it:

```sh
docker compose exec db psql -U postgres -c "DROP DATABASE name_it_printed"
```

At most a day of work can be lost. If that is too much, ask the hosting team for continuous PostgreSQL archiving.

Backups contain client data and are not encrypted by the app. The storage must be.

## Watching it

- **Partner Ops → System Status** shows errors, slow requests, disk space, and the last backup and its restore test.
- Let your monitoring tool open `https://…/api/health` every minute. It answers `503` when the database is down. The word `attention` means that the app works, but System Status shows a problem.
- Logs are one JSON line per event: `docker compose logs app`. When a person reports an error reference, search for it there. The log never contains supplier links.

## Limits

- One server. If it stops, the app is offline until it returns.
- Tested with 60 requests at the same moment, all answered within 1 second on a laptop.
- Request limits are per person and per address. A large attack from many addresses must be stopped by the hosting provider.

## Before real client data goes in

- [ ] ESDS login works, and each role sees only what it should
- [ ] Backups go to another machine, and one restore was tried there
- [ ] The monitoring tool sends an alert to a named person
- [ ] An outside company has tested the security, and its findings are fixed
