# The service

The API accepts work and workers do it. This page follows one request, explains the decisions behind the design,
and shows how to use the API. [operations.md](operations.md) shows how to put it on a server.

## One request, step by step

Somebody wants to hide a message in a photo they uploaded before.

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant D as PostgreSQL
    participant R as Redis
    participant W as Worker
    participant S as File storage
    C->>A: POST /v1/stego/embed
    A->>D: Does this photo belong to them?
    A->>R: Encrypted password and message, for an hour at most
    A->>D: Save the job and an entry in the audit log
    A->>R: Job ID
    A-->>C: 202 Accepted, with the job ID
    R->>W: Job ID
    W->>D: Take the job, unless somebody else has
    W->>R: Read the password and delete it
    W->>S: Get the photo, store the result
    W->>D: Job done
    C->>A: GET /v1/jobs/{id}
    A-->>C: done, with the ID of the new file
```

## Decisions

**The database decides, the queue only wakes up workers.** A job is saved before its ID goes to the queue. To
start it, a worker changes its status from "queued" to "running" in one step, and only one worker can succeed.
So a message that arrives twice does no harm, and one that gets lost is sent again after a minute.

**Jobs that kill their worker are not tried again.** An image that uses up one worker's memory would do the same
to the next. When its time is up, the job is marked as failed.

**Passwords and messages are never stored.** They wait in Redis for a worker, encrypted and for an hour at most.
Redis keeps them in memory only and never writes to disk. An extracted message can be picked up for 15 minutes.
Neither the database nor its backups ever contain any of this.

**One master key, kept outside the database.** Every campaign has a random key of its own, encrypted with a key
derived from the master key and tied to that campaign. Somebody who steals the database can neither trace nor
remove marks.

**A repeated request is answered once.** If the connection breaks, a client cannot know whether its request
arrived. With an `Idempotency-Key` header it can just send it again. The key is saved in the same transaction as
the job. If two identical requests arrive at the same moment, the database makes the second one wait and then
gives it the first one's answer.

**A file is on record before it exists.** The database entry is written first, with an expiry date a few minutes
ahead. If anything fails halfway, the file is deleted when that date has passed. No image is ever left behind
unnoticed.

**Something that belongs to others does not exist.** Every ID is looked up together with the account that asks.
Other people's files give the same answer as IDs that were never used.

**Images are opened in a box.** They come from strangers, and image libraries have had serious holes. Workers run
without root rights, on a read-only disk, with limited memory and time, and cannot reach the internet.

**There is one door.** Caddy stands in front of everything. It serves the page, takes care of HTTPS, and passes on only
what belongs to the API. Everything else, such as the metrics, cannot be reached from outside.

**First who, then what.** A file is only read after checking who sends it, and only as many at once as fit into the
memory. All others wait, and their connection simply gets slower.

**Strangers can try everything.** A guest account needs no address and no password. It has less space, and after a day
it is deleted with everything in it. The page uses such an account.

## Using the API

Everything is documented at <http://localhost:8000/docs> while the service runs. A short session:

```bash
API=http://localhost:8000/v1
curl -s $API/auth/register -H 'Content-Type: application/json' \
  -d '{"email": "me@example.com", "password": "correct horse battery"}'
TOKEN=$(curl -s $API/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "me@example.com", "password": "correct horse battery"}' | jq -r .access_token)

FILE=$(curl -s $API/files -H "Authorization: Bearer $TOKEN" -F file=@photo.jpg | jq -r .id)
JOB=$(curl -s $API/campaigns -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"name\": \"Q3 report\", \"file_id\": \"$FILE\", \"recipients\": [\"Amit\", \"Maria\"]}" | jq -r .job_id)
curl -s $API/jobs/$JOB -H "Authorization: Bearer $TOKEN"
```

- **Programs should use an API key** (`POST /v1/api-keys`), sent in the same header as the token. It is valid until
  it is revoked, and it cannot create further keys.
- **Every error looks the same:** `{"error": {"code": "not_found", "message": "There is no file with this ID."}}`.
  The code never changes, the message may.
- **Lists come in pages.** Pass `next_cursor` as `cursor` to get the next one.
- **If the connection breaks** or the answer is 502 or 503, send the same request again, with the same
  `Idempotency-Key`. Nothing is ever done twice.
- **To try it without an account**, get a token from `POST /v1/auth/guest`.
- **`DELETE /v1/account`** deletes an account with everything in it.

| Limit | Value |
| --- | --- |
| Size of an upload | 25 MB, and 50 MB for a leak to be traced |
| Size of an image | 50 million pixels |
| Recipients of a campaign | 100 |
| Storage of one account | 2 GB, and 100 MB for guests |
| Unfinished jobs of one account | 20, and 5 for guests |
| Requests per minute | 600 for one account, 60 of them may start jobs |
| Logins per minute | 10 from one address, 30 to one account |
| New guests from one address | 10 per minute, 40 per day |

| What | How long it is kept |
| --- | --- |
| Uploaded files and results | A day |
| Marked copies | A week. Tracing works without them |
| Campaigns with their original and traces | Until they are deleted |
| Jobs | 30 days |
| Audit log | Until the account is deleted |
| Guests with everything they have | A day |

## Running it

`python3 deploy/create_env.py` creates `deploy/.env` with random secrets. **Keep a copy of the master key.** Without
it, no existing campaign can be traced anymore. After that, `docker compose up --build --detach --wait` starts:

| Address | What is there |
| --- | --- |
| <http://localhost:8000> | The page |
| <http://localhost:8000/docs> | The documentation of the API |
| <http://localhost:3000> | The dashboard, with alerts and the state of the machine |

| Variable in `deploy/.env` | Meaning | Default |
| --- | --- | --- |
| `PORT`, `GRAFANA_PORT` | Where to listen, only on this machine | 8000, 3000 |
| `WORKERS` | How many jobs run at the same time | 2 |
| `WORKER_MEMORY` | Memory for all of them together. The largest images need up to 1.7 GB each | 4g |
| `ATTEMPTS_PER_MINUTE` | How many accounts one address may create or log in to | 10 |
| `ALERT_WEBHOOK` | Where alerts are sent, see [operations.md](operations.md#alerts) | nowhere |

**Another file storage** needs no change in the code: set `STEG_STORAGE_URL` and the two keys to those of any service
that speaks the S3 protocol, such as Amazon S3 or Cloudflare R2.
