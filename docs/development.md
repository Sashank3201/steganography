# Development

You need [uv](https://docs.astral.sh/uv/) and [Docker](https://docs.docker.com/get-started/get-docker/). The tests use
a real database, queue and file storage, because imitations would hide the interesting mistakes:

```console
$ docker compose -f deploy/compose.dev.yaml up --detach --wait
$ uv sync --all-groups --extra service
$ uv run pre-commit install
$ uv run pytest --cov -n auto
$ uv run ruff check && uv run mypy
```

| Folder | What is in it |
| --- | --- |
| `engine/` | The library: encryption, error correction, image formats, detector, marks and tracing. No web or command-line code. |
| `cli/` | The `steg` command, a thin layer over the engine |
| `service/` | The API, the workers, the database tables and their migrations |
| `web/` | The page. Plain HTML, CSS and JavaScript, so there is nothing to build |
| `standalone/` | The same page without a server: the engine runs in the visitor's browser |
| `deploy/` | Everything that is needed to start the service, on a laptop or on a server |
| `examples/` | A script that leaks a picture and traces it, using only the API |
| `benchmarks/` | The scripts behind every number and chart, and the training of the detector |
| `tests/` | See below |

## Tests that need more

| What | How to run it |
| --- | --- |
| The page without a server | `python3 standalone/build.py --serve`, then `PAGE=http://localhost:9000 uv run pytest tests/browser` |
| The page in a real browser | Start the system with `docker compose up --build --detach --wait`, then `PAGE=http://localhost:8000 uv run pytest tests/browser`. For Firefox or Safari's engine, run `uv run playwright install firefox webkit` and add `ENGINE=firefox` or `ENGINE=webkit` |
| Releases, a rollback and a disaster | `docker compose build`, then `REHEARSE=1 uv run pytest tests/server`. Needs the ports 80 and 443 |
| Fuzzing | `uv run python -m tests.fuzz`, or `python -m tests.fuzz jpeg --seconds 600` for a single target |
| Alerts | `promtool test rules alerts.test.yaml` in `deploy/monitoring` |

GitHub runs all of them on every push, together with Bandit, Semgrep, pip-audit and Trivy.

## Good to know

- **There are two versions of the page,** and only one file differs. `web/api.js` asks the server, and `standalone/api.js`
  does the work itself. Both offer the same six functions, so the page cannot tell them apart. The browser version loads
  [Pyodide](https://pyodide.org), which is Python for browsers, and runs the same engine as the workers.
- **The page needs no restart.** Its files are read from `web/` directly, so a change is visible after a reload.
- **Where to find what in `web/`:** `trace.js` tells the story of the five copies, and `tools.js` contains the other
  tools. `darkroom.js` damages pictures and draws what glows, `lamp.js` moves the lamp, and `ui.js` has small helpers.
- **The page has strict rules** about where scripts and styles may come from. If something does not appear, look into the
  console of the browser first. Styles that are set by a script are allowed, `style="…"` in the HTML is not.
- **"Too many requests"** after running the browser tests all day? `docker compose restart queue` forgets all limits.
- **To change a table**, edit `service/db/models.py`, then run
  `uv run --extra service alembic revision --autogenerate -m "what changed"`. A test compares the two. The version
  before has to keep working on the new tables, see [operations.md](operations.md#what-happens-during-a-release).
- **Everything from others is pinned by its fingerprint.** Dependabot suggests updates once a month. Only Pyodide has to be
  updated by hand, with two lines at the top of `standalone/build.py`.
- **A crash that fuzzing finds** is saved as a file. Move it to `tests/fuzz/regressions`, and it becomes a test.
