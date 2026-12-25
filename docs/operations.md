# Running it on a server

How to put the service on the internet, and how to look after it. All of it was rehearsed on a fresh Ubuntu 24.04
system, and [a test](../tests/server/test_server.py) repeats the releases, the rollback and the restore on every push.
Only one thing could not be tried without a real domain name: getting a real certificate for it.

## Choose a server

You need a **virtual server**, also called VPS, VM or Droplet: a small computer in a data centre that is always on and
that belongs to you alone. Normal web hosting, or a service such as Vercel, is not enough, because this project consists
of eleven programs that run all the time. [Without a server](#without-a-server), there is a smaller version.

| | Good | At least | Why |
| --- | --- | --- | --- |
| Processor | 4 cores, Intel or AMD | 2 cores | Every worker keeps one core busy. **Not ARM** (Ampere, Graviton): a library that reads JPEG files does not exist for it |
| Memory | 8 GB | 4 GB | The service needs about 2 GB, and the largest images up to 1.7 GB each |
| Disk | 80 GB | 40 GB | 10 GB for the system and the programs, up to 5 for the files of guests, and up to 2 for every account |
| System | Ubuntu 24.04 | the same | The script below is made for it |
| Address | A public IPv4 address | the same | The service only answers on IPv4 |
| Login | An SSH key | the same | Passwords can be guessed, and all day long somebody tries |

- **Place:** near the people who will visit it. Then every answer is faster.
- **Firewall:** some providers have one of their own. Open the ports 22, 80 and 443 there, or nobody gets through.
- **Small servers:** with less than 8 GB, the script below lets only one job run at a time, and adds 2 GB of swap.

You also need a **domain name**, because HTTPS needs a name, not only an address.

## Set it up

1. **Point the name to the server.** Where you bought the domain, add an `A` record with the address of the server.
   Leave out the `AAAA` record: the service only answers on IPv4, because Docker would hide the addresses of IPv6
   visitors, and the limits per address would hit everybody at once.

2. **Prepare the server.** Log in with SSH and run these two lines, with your own name at the end:

   ```bash
   sudo git clone https://github.com/sashank3201/steganography /opt/steg
   sudo /opt/steg/deploy/prepare_server.sh demo.example.com
   ```

   This installs Docker, closes everything but SSH and the website, switches SSH to keys only, turns on automatic
   security updates, and creates all passwords. It is safe to run it again.

3. **Tell GitHub about it.** The script ends with three values. Copy them to the repository on GitHub, under
   *Settings > Secrets and variables > Actions*: `SITE` and `HOST_KEY` as variables, `DEPLOY_KEY` as a secret.

4. **Save the file `/opt/steg/deploy/.env`** in your password manager. It contains the master key. Without it, no
   backup can be read and no leak can be traced.

From now on, every push to the main branch that passes all tests goes live by itself. To start without waiting for the
next push, open the last run under *Actions* and choose *Re-run all jobs*.

## What happens during a release

GitHub publishes the images it has just tested, and calls [`release.py`](../deploy/release.py) on the server over SSH.
The key it uses can do nothing else there: no commands, no files, no tunnels. The script then

1. checks that the commit is really part of the main branch, and fetches the images,
2. updates the database while the old version is still running,
3. starts the new API next to the old one and waits until it is healthy,
4. tells the web server to send new visitors to the new API, lets the old one finish, and stops it,
5. does the same with the workers, which finish their current jobs first,
6. visits the website like anybody else.

If one of these steps fails, the old version stays or comes back, and the release is marked as failed on GitHub. The
details are in `/opt/steg/deploy/release.log`, not on GitHub, because everybody can read what GitHub shows.

**The one rule for this to work:** every change to the database has to leave the version before it working. Add a
column in one release and use it in the next. Remove a column only when no running version uses it anymore.

By hand, for example to go back to an older version:

```bash
sudo -u deploy python3 /opt/steg/deploy/release.py 0123456789abcdef0123456789abcdef01234567
```

## Backups

Backups go to the storage of another company, because a backup on the same server burns with it. Anything that speaks
the S3 protocol works, for example Backblaze B2, Cloudflare R2 or Amazon S3. Create a bucket and a key that may only use
this bucket, and add this to `/opt/steg/deploy/.env`:

```bash
BACKUP_URL=https://s3.example.com
BACKUP_REGION=eu-central
BACKUP_BUCKET=my-backups
BACKUP_ACCESS_KEY=...
BACKUP_SECRET_KEY=...
```

Every night at 02:17 UTC, [`backup.py`](../deploy/backup.py) copies the database and all files there. Everything is
encrypted before it leaves the server, names included. Each day is kept for a week. To try it at once:

```bash
sudo -u deploy python3 /opt/steg/deploy/backup.py
```

**To get everything back** as it was on a certain day:

```bash
sudo -u deploy python3 /opt/steg/deploy/backup.py restore 2026-12-24
```

**On a new server**, prepare it as above, but replace the new `deploy/.env` with the one from your password manager
before the first release. Then release, and restore.

## Alerts

Seven things trigger an alert: the API or the database is down, many requests fail, the queue backs up, jobs break, the
disk is almost full, or the last backup is too old. To get them on your phone, install the app of
[ntfy](https://ntfy.sh), subscribe to a topic with a long random name, and add this line to `/opt/steg/deploy/.env`, with
your topic in it. The rest tells ntfy how to turn an alert into a short text:

```bash
ALERT_WEBHOOK=https://ntfy.sh/YOUR-TOPIC?template=yes&title=%7B%7B.status%7D%7D%3A%20%7B%7B.commonLabels.alertname%7D%7D&message=%7B%7Brange%20.alerts%7D%7D%7B%7B.annotations.summary%7D%7D%20%7B%7Bend%7D%7D
```

Then run `docker compose up --detach alertmanager` in `/opt/steg/deploy`. Any other service that accepts webhooks from
Prometheus works, too.

These alerts come from the server itself, so they cannot tell you that the whole server is gone. Let an outside service
such as [UptimeRobot](https://uptimerobot.com) visit `https://YOUR-SITE/healthz` every few minutes.

## Look inside

The dashboard is not on the internet. This opens a tunnel, and then it is at <http://localhost:3000>:

```bash
ssh -L 3000:localhost:3000 YOUR-SERVER
```

![The dashboard](images/dashboard.png)

Everything else happens in `/opt/steg/deploy`, where Docker Compose finds all settings:

```bash
docker compose ps                                  # What is running?
docker compose logs --since 1h api | grep '"error"'  # What went wrong?
docker compose logs api worker | grep 3f1c0a…      # Everything about one request
```

Every answer of the API has an `X-Request-ID` header. The log of the API and of the workers mentions the same number, so
one search shows the whole way of a request. The log never contains messages, passwords, names or pictures.

## When an alert goes off

| Alert | What to do |
| --- | --- |
| `ApiDown` | `docker compose ps` and `docker compose logs --tail 50 api`. If it began with a release, go back to the version before. |
| `DatabaseDown` | `docker compose logs --tail 50 database`. Most often, the disk is full. |
| `ManyErrors` | Look for `"error"` in the log of the API. The dashboard shows which requests fail. |
| `QueueBacksUp` | Is the worker running? If it is just busy, raise `WORKERS` in `.env` to the number of cores. |
| `JobsBreak` | `docker compose logs worker`, and look for `"error"`. |
| `DiskAlmostFull` | `docker system df` shows what uses the space. `docker image prune --all` removes old versions. |
| `BackupMissing` | `journalctl -t steg-backup` shows what the last backup said. |

## Settings

All of them go into `/opt/steg/deploy/.env`. `docker compose up --detach` applies them.

| Name | Meaning |
| --- | --- |
| `SITE` | The name of the website. Caddy gets a certificate for it by itself. |
| `WORKERS`, `WORKER_MEMORY` | How many jobs run at the same time, and how much memory they may use (2 and 4g, or 1 and 2g on a small server). |
| `MASTER_KEY` | Protects the secret keys of all campaigns, and all logins. Without it, no leak can be traced. |
| `…_PASSWORD` | Passwords between the parts of the service. Nobody ever has to type them, except for Grafana's. |
| `BACKUP_…`, `ALERT_WEBHOOK` | See above. |

## Without a server

The page also exists in a version that does everything in the visitor's browser. That is what
<https://who-leaked.vercel.app> shows. It has no accounts, no API and no dashboard, and it turns JPEG files into PNG. But
it costs nothing, nobody can overload it, and nobody has to look after it.

`python3 standalone/build.py` writes it to `standalone/dist`: plain files, which any web host can serve. Vercel gets
them in a form of its own, together with the security headers. The project there contains only one small file,
[vercel.sh](../standalone/vercel.sh), which fetches this repository and builds the page.

- **To publish a new version,** open the project in Vercel, choose the latest deployment, and press "Redeploy".
- **The free plan** includes [100 GB of traffic per month](https://vercel.com/docs/plans/hobby), for all projects
  together. A visitor loads up to 30 MB, once, so this is enough for more than 3,000 new visitors.
- **Every Monday,** GitHub [visits the page](../.github/workflows/demo.yml) in three browsers and traces a leak.
