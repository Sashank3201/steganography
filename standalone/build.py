"""Build the page that works without a server: a folder of plain files that any web host can serve.

python3 standalone/build.py            writes it to standalone/dist
python3 standalone/build.py --serve    also shows it at http://localhost:9000
python3 standalone/build.py --vercel   writes it to .vercel/output, in the form that Vercel wants

This needs nothing but Python. What comes from others is checked against its fingerprint.
"""

from __future__ import annotations  # Macs come with an old version of Python.

import argparse
import hashlib
import io
import json
import shutil
import tarfile
import urllib.request
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from os import PathLike
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "standalone"
CACHE = HERE / ".cache"
DIST = HERE / "dist"
VERCEL = ROOT / ".vercel" / "output"

# Python for browsers. Its list of packages contains the fingerprint of each of them, so this one
# number vouches for everything.
PYODIDE = "314.0.8"
PYODIDE_SHA256 = "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb"
RUNTIME = (
    "pyodide.mjs",
    "pyodide.asm.mjs",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
    "pyodide-lock.json",
)
PACKAGES = ("numpy", "opencv-python", "pillow", "cryptography", "argon2-cffi")

OURS = (
    "engine/**/*.py",
    "engine/detect/detectors.npz",
    "service/__init__.py",
    "service/worker/__init__.py",
    "service/worker/reports.py",
    "standalone/__init__.py",
    "standalone/in_browser.py",
)

HEADERS = {
    # As strict as on the server. "wasm-unsafe-eval" sounds worse than it is: it allows programs
    # like Python that were compiled for browsers, but no JavaScript from strangers.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; "
        "style-src 'self'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; "
        "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

# Lets visitors install the page like an app.
ICON = '<link rel="icon" href="assets/icon.svg">'
INSTALLABLE = """
<link rel="apple-touch-icon" href="apple-touch-icon.png">
<link rel="manifest" href="manifest.webmanifest">"""

# For the folder with the program. Its name changes with its content, so it never gets old.
KEEP_FOREVER = {"Cache-Control": "public, max-age=31536000, immutable"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the page that works without a server.")
    parser.add_argument("--vercel", action="store_true", help="write what Vercel wants")
    parser.add_argument("--serve", action="store_true", help="show the page on this computer")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--address", default="", help="where the page will be, for link previews")
    arguments = parser.parse_args()

    if arguments.vercel:
        build(VERCEL / "static", arguments.address)
        (VERCEL / "config.json").write_text(json.dumps(vercel_settings(), indent=2))
        return
    build(DIST, arguments.address)
    if arguments.serve:
        serve(arguments.port)


def build(folder: Path, address: str) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(ROOT / "web", folder, ignore=shutil.ignore_patterns("docs"))
    for page in ("index.html", "terms.html"):
        replace(folder / page, 'data-runs="server"', 'data-runs="browser"')
    # Other websites only show the picture of a link if they get its full address.
    picture = "/assets/preview.jpg"
    replace(folder / "index.html", f'"{picture}"', f'"{address}{picture}"')
    replace(folder / "index.html", ICON, ICON + INSTALLABLE)
    shutil.copytree(HERE / "app", folder, dirs_exist_ok=True)
    shutil.copy(HERE / "api.js", folder)

    program = python_with_packages() | {"engine.zip": our_code()}
    contents = b"".join(name.encode() + content for name, content in sorted(program.items()))
    name = f"python-{hashlib.sha256(contents).hexdigest()[:12]}"
    (folder / name).mkdir()
    for file, content in program.items():
        (folder / name / file).write_bytes(content)

    shutil.copy(HERE / "worker.js", folder)
    replace(folder / "worker.js", 'FOLDER = "python"', f'FOLDER = "{name}"')
    size = sum(len(content) for file, content in program.items() if not file.endswith(".mjs"))
    replace(folder / "worker.js", "TOTAL = 0", f"TOTAL = {size}")
    make_offline(folder)
    print(f"Built {folder}. A visitor loads {size / 1e6:.0f} MB the first time.")


def make_offline(folder: Path) -> None:
    """Tell the page which files it has to keep to work without internet."""
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    names = ["/", *(f"/{path.relative_to(folder).as_posix()}" for path in files)]
    everything = b"".join(path.read_bytes() for path in files)
    shutil.copy(HERE / "offline.js", folder)
    version = f"page-{hashlib.sha256(everything).hexdigest()[:12]}"
    replace(folder / "offline.js", 'VERSION = "page"', f'VERSION = "{version}"')
    replace(folder / "offline.js", "FILES = []", f"FILES = {json.dumps(names)}")


def python_with_packages() -> dict[str, bytes]:
    address = f"https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE}.tgz"
    files = {}
    with tarfile.open(fileobj=io.BytesIO(download(address, PYODIDE_SHA256))) as archive:
        for name in RUNTIME:
            if file := archive.extractfile(f"package/{name}"):
                files[name] = file.read()

    known = json.loads(files["pyodide-lock.json"])["packages"]
    needed: set[str] = set()
    open_questions = list(PACKAGES)
    while open_questions:
        name = open_questions.pop()
        if name not in needed:
            needed.add(name)
            open_questions += known[name]["depends"]
    for name in sorted(needed):
        file_name = known[name]["file_name"]
        address = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/{file_name}"
        files[file_name] = download(address, known[name]["sha256"])
    files["packages.json"] = json.dumps({"packages": sorted(needed)}).encode()
    return files


def our_code() -> bytes:
    """Pack the engine and the few other files that the page needs."""
    output = io.BytesIO()
    paths = sorted({path for pattern in OURS for path in ROOT.glob(pattern)})
    named = {str(path.relative_to(ROOT)): path for path in paths}
    named["jpeglib.py"] = HERE / "jpeglib.py"
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in named.items():
            # Always the same date, so that the same code always gives the same file.
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), path.read_bytes())
    return output.getvalue()


def download(address: str, fingerprint: str) -> bytes:
    """Get a file, or stop if it is not exactly the one we expect."""
    kept = CACHE / fingerprint
    if kept.exists():
        return kept.read_bytes()
    print("Downloading", address)
    # The address always starts with one of the two above.
    # nosemgrep: dynamic-urllib-use-detected
    with urllib.request.urlopen(address, timeout=120) as response:  # noqa: S310  # nosec B310
        content: bytes = response.read()
    if hashlib.sha256(content).hexdigest() != fingerprint:
        raise SystemExit(f"{address} is not the file that we know. Nothing was built.")
    CACHE.mkdir(exist_ok=True)
    kept.write_bytes(content)
    return content


def replace(path: Path, old: str, new: str) -> None:
    before, found, after = path.read_text().partition(old)
    if not found:
        raise SystemExit(f"{path} should contain {old}")
    path.write_text(before + new + after)


def vercel_settings() -> dict[str, object]:
    return {
        "version": 3,
        "routes": [
            {"src": "/python-.*", "headers": KEEP_FOREVER, "continue": True},
            {"src": "/.*", "headers": HEADERS, "continue": True},
            {"handle": "filesystem"},
        ],
    }


class _Handler(SimpleHTTPRequestHandler):
    def guess_type(self, path: str | PathLike[str]) -> str:
        types = {
            ".mjs": "text/javascript",
            ".wasm": "application/wasm",
            ".webmanifest": "application/manifest+json",
            ".webp": "image/webp",
            ".woff2": "font/woff2",
        }
        return types.get(Path(path).suffix) or super().guess_type(path)

    def end_headers(self) -> None:
        more = KEEP_FOREVER if self.path.startswith("/python-") else {}
        for name, value in {**HEADERS, **more}.items():
            self.send_header(name, value)
        super().end_headers()

    def log_message(self, *_: object) -> None:
        pass


def serve(port: int) -> None:
    print(f"The page is at http://localhost:{port}. Stop with Ctrl+C.", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), partial(_Handler, directory=DIST)).serve_forever()


if __name__ == "__main__":
    main()
