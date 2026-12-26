# steg-platform

**Hides encrypted data in images that survives JPEG recompression, and traces leaked images back to the recipient.**
Built from scratch in Python, together with the detector that attacks it.

[![Somebody leaks a page, crops, shrinks, compresses, turns and blackens it, and is still found](docs/images/demo.gif)](https://who-leaked.vercel.app)

Five people get the same confidential page. Every copy carries an invisible mark of its own. One leaks, and the program
finds out whose copy it was, even after all of this. It also shows the evidence: the mark glows where it was found.

**[Try it now: who-leaked.vercel.app](https://who-leaked.vercel.app)** · No sign-up, and your pictures never leave your
browser. After the first visit, it even works without internet. Or
[start the complete system on your own computer](#quick-start).

## How it is built

```mermaid
flowchart LR
    visitor([Visitor]) -->|HTTPS| web[Caddy<br/>web page]
    program([Program]) -->|HTTPS| web
    web --> api[API<br/>FastAPI]
    api -->|accounts, jobs, campaigns| database[(PostgreSQL)]
    api -->|job IDs, encrypted passwords| queue[(Redis)]
    api -->|images| storage[(File storage<br/>S3 protocol)]
    queue --> worker[Workers<br/>Celery + engine]
    worker -->|results| database
    worker <-->|images| storage
```

The API checks requests, stores files and queues jobs. Workers do everything that takes time, without access to the
internet and without any rights on their machine, because the images they open come from strangers.
[docs/service.md](docs/service.md) follows a request through the system and explains the decisions behind it.

**The live demo needs none of this.** It runs the same engine in the visitor's browser, because Python also exists as
[WebAssembly](https://pyodide.org), and only one file of the page is exchanged for it. So it costs nothing, and pictures
stay where they are. Accounts, the API and marking JPEG files directly are only part of the complete system.

## What it can do, measured

**A leak is found after almost any editing.** Out of 100 photos, all were traced after cropping away half, shrinking to
half the size, JPEG quality 30, rotating, or a screenshot, and 98 after several of these together. Nobody was blamed
wrongly in 3,920 tries, and the risk has a [proven upper limit](docs/leak-tracing.md) of one in a million.

![The original, a marked copy, the mark itself and a leak](docs/charts/marks.png)

**Hidden messages go unnoticed up to a point.** A detector gets a clean and an altered photo and has to pick the altered
one. For up to 512 bytes in a small photo, it does no better than tossing a coin against the adaptive method (green).
The two simple ones give themselves away much earlier.

![Detection rate against message size for three hiding methods](docs/charts/detection.svg)

**Robust messages survive being saved again.** A 28-byte message came back from all 100 test photos after saving them at
quality 95 to 50, and from 99 of them at quality 40, where more than a tenth of the bits arrive wrong.

![Messages read back and wrong bits against JPEG quality](docs/charts/robustness.svg)

[docs/benchmarks.md](docs/benchmarks.md) has all numbers, how they were measured, and one command to repeat them.

## Key features

- **An engine of its own:** adaptive JPEG embedding with syndrome-trellis codes, quantization index modulation,
  Reed-Solomon codes and spread-spectrum marks, written from scratch. Only encryption (AES-256-GCM, Argon2id) comes from
  established libraries, on purpose.
- **A detector** with statistical tests and a trained model that says how suspicious a picture is. It is honest about its
  [limits](THREAT_MODEL.md).
- **An API** with accounts, keys, limits, idempotent requests and an audit log, documented at `/docs`.
- **Hostile files are expected.** Fuzzing found one crash. After that was fixed, nine million more broken files caused
  none. Every push is fuzzed again and scanned by four security tools. [THREAT_MODEL.md](THREAT_MODEL.md) lists what is
  protected, how that was checked, and what is not.
- **Ready to run:** one command starts everything, including a dashboard, alerts, and logs in which one number follows a
  request from the API to the worker.

## In production

On a server, every push that passes all tests goes live by itself. [docs/operations.md](docs/operations.md) shows how to
set one up in three steps. All of this was rehearsed and measured:

- **Releases interrupt nobody.** Four versions were released in a row while eight visitors used the site without a
  pause. All 13,001 requests were answered. A broken version never gets a visitor: the old one simply stays.
- **The backup works.** After deleting everything on the server, one command brought it all back in 26 seconds, and a
  leak could still be traced to the right person.
- **Fifty busy people are fine.** Nothing failed, and 95% of all uploads were answered within 0.43 seconds. Each worker
  hides a message in 72 photos of three megapixels per minute. If there is more to do, jobs wait for their turn.

![The dashboard. The red areas are an alert: the disk of the test machine was almost full](docs/images/dashboard.png)

## Quick start

You need [Docker](https://docs.docker.com/get-started/get-docker/). This starts the page at <http://localhost:8000>:

```bash
git clone https://github.com/sashank3201/steganography && cd steganography
python3 deploy/create_env.py
docker compose up --build --detach --wait
```

The page of the live demo needs nothing but Python. This starts it at <http://localhost:9000>:

```bash
python3 standalone/build.py --serve
```

The command line needs [uv](https://docs.astral.sh/uv/):

```bash
uv run steg embed photo.jpg stego.jpg --message "Meet at the usual place, 9pm" --mode robust
uv run steg extract stego.jpg
uv run steg analyze stego.jpg
```

[More about the command line](docs/command-line.md) · [Using the API](docs/service.md#using-the-api) ·
[Development and tests](docs/development.md)

## Known limits

- **Tracing names a copy, not a culprit.** The copy may have been stolen from its recipient. Tell people that their
  copies are marked. That is fair, and it prevents leaks better than finding them.
- **Marks do not survive everything.** Shrinking a page of text to a quarter erases them in 42% of cases, and so does
  drawing it again. Then nobody is named.
- **Resizing and cropping destroy a hidden message.** Only marks for tracing survive that. Many chat apps and social
  networks resize photos, so send the image as a file.
- **You choose: unnoticed or robust.** A message that survives recompression is found by a detector at once.
- **The detector was trained on photos.** Drawings and screenshots can look suspicious without hiding anything, and a
  high suspicion is never proof.

**What I would build next:** marks that survive a photo of a printed page, a neural network as a second detector, and
workers on several machines.

[progress.md](progress.md) tells how all of this came about: every phase, every decision, and every mistake.

## License

[MIT](LICENSE): use it for whatever you like, as long as you keep the notice. The typefaces of the web page have their own
free licenses: [Hanken Grotesk](web/assets/hanken-grotesk-LICENSE.txt) and
[League Gothic](web/assets/league-gothic-LICENSE.txt).
