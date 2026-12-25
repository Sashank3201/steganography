"""Rehearse what happens on the real server: releases, a rollback and a disaster.

This starts a second, complete system with its own data. It needs Docker, the finished images and
the ports 80 and 443, so it only runs when asked:

    docker compose build
    REHEARSE=1 uv run pytest tests/server
"""

import os
import re
import shutil
import ssl
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest

pytestmark = pytest.mark.skipif("REHEARSE" not in os.environ, reason="See the top of this file.")

ROOT = Path(__file__).parents[2]
REGISTRY = "127.0.0.1:5055"
STORAGE = re.findall(r"image: (chrislusf/\S+)", (ROOT / "deploy/compose.yaml").read_text())[0]
SETTINGS = f"""
COMPOSE_PROJECT_NAME=steg-rehearsal
COMPOSE_FILE=compose.yaml:compose.prod.yaml
REGISTRY={REGISTRY}
SITE=localhost
GRAFANA_PORT=3055
BACKUP_URL=http://172.17.0.1:8055
BACKUP_BUCKET=steg-backup
BACKUP_ACCESS_KEY=backup
BACKUP_SECRET_KEY=only-for-this-test
"""


def run(*command: str, folder: Path = ROOT, text: str | None = None) -> str:
    done = subprocess.run(
        command, cwd=folder, input=text, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, f"{command}\n{done.stdout}\n{done.stderr}"
    return done.stdout.strip()


class Server:
    """A clone of the repository that is used like the one on a real server."""

    def __init__(self, folder: Path) -> None:
        self.origin, self.deploy = folder / "origin", folder / "server" / "deploy"
        run("git", "clone", "--quiet", "--no-hardlinks", str(ROOT), str(self.origin))
        run("git", "clone", "--quiet", str(self.origin), str(folder / "server"))
        run(sys.executable, "create_env.py", folder=self.deploy)
        with (self.deploy / ".env").open("a") as settings:
            settings.write(SETTINGS)

    def publish(self, change: str = "", dockerfile: str = "") -> str:
        """Do what CI does: name the images after their version and push them."""
        (self.origin / "web/new.txt").write_text(change)
        run("git", "add", ".", folder=self.origin)
        author = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
        run("git", *author, "commit", "--quiet", "--message", "Test", folder=self.origin)
        commit = run("git", "rev-parse", "HEAD", folder=self.origin)
        web = run("git", "log", "-1", "--format=%H", "--", "deploy/web.Dockerfile")
        platform = f"{REGISTRY}/steg-platform:{commit}"
        run("docker", "build", "--tag", platform, "-", text=f"FROM steg-platform\n{dockerfile}")
        run("docker", "tag", "steg-web", f"{REGISTRY}/steg-web:{web}")
        for image in (platform, f"{REGISTRY}/steg-web:{web}"):
            run("docker", "push", "--quiet", image)
        return commit

    def script(self, *command: str) -> tuple[int, str]:
        """Run a script of the server. Its certificate is not signed by anybody we know."""
        (self.deploy / ".curlrc").write_text("insecure\n")
        done = subprocess.run(
            [sys.executable, *command],
            cwd=self.deploy,
            env={**os.environ, "CURL_HOME": str(self.deploy)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
            check=False,
        )
        return done.returncode, done.stdout

    def compose(self, *arguments: str) -> str:
        return run("docker", "compose", *arguments, folder=self.deploy)

    def visit(self, path: str, method: str = "GET", body: object = None) -> httpx2.Response:
        """Ask like a visitor, but trust the certificate that this very server has made."""
        root = self.deploy / "root.crt"
        self.compose("cp", "web:/data/caddy/pki/authorities/local/root.crt", str(root))
        trusted = ssl.create_default_context(cafile=root)
        return httpx2.request(method, f"https://localhost{path}", json=body, verify=trusted)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    server = Server(tmp_path_factory.mktemp("rehearsal"))
    port = f"{REGISTRY}:5000"
    run("docker", "run", "--detach", "--name", "steg-rehearsal-registry", "-p", port, "registry:2")
    try:
        yield server
    finally:
        run("docker", "rm", "--force", "steg-rehearsal-registry", "steg-rehearsal-elsewhere")
        server.compose("--profile", "*", "down", "--volumes", "--timeout", "5")
        shutil.rmtree(server.deploy.parent)


@pytest.fixture(scope="module")
def first(server: Server) -> str:
    """The first version is live."""
    commit = server.publish("first")
    status, output = server.script("release.py", commit)
    assert status == 0, output
    return commit


def test_a_new_version_replaces_the_old_one(server: Server, first: str) -> None:
    before = server.compose("ps", "--quiet", "api", "worker", "web").split()

    commit = server.publish("second")
    status, output = server.script("release.py", commit)

    assert status == 0, output
    assert server.visit("/new.txt").text == "second"
    after = server.compose("ps", "--quiet", "api", "worker", "web").split()
    # The web server is the only one who did not have to restart.
    assert len(before) == len(after) == 3
    assert len(set(before) & set(after)) == 1


def test_a_broken_version_never_gets_a_visitor(server: Server, first: str) -> None:
    good = server.publish("good")
    assert server.script("release.py", good)[0] == 0
    # A version takes almost a gigabyte, so only this one and the one before may still be there.
    versions = run("docker", "image", "ls", "--format", "{{.Tag}}", f"{REGISTRY}/steg-platform")
    assert good in versions.split()
    assert len(versions.split()) == 2
    crash = "USER root\nRUN echo 'raise RuntimeError' >> $(find /app -path '*service/api/app.py')"

    bad = server.publish("bad", f"{crash}\nUSER steg")
    status, output = server.script("release.py", bad)

    assert status == 1
    assert f"Version {good[:7]} is still live." in output
    assert server.visit("/new.txt").text == "good"
    assert server.visit("/healthz").status_code == 200
    assert len(server.compose("ps", "--quiet", "api").split()) == 1


def test_only_commits_of_this_repository_can_go_live(server: Server, first: str) -> None:
    for unknown in ("0" * 40, "HEAD", f"{first}; reboot"):
        status, _ = server.script("release.py", unknown)
        assert status != 0


def test_everything_comes_back_after_a_disaster(server: Server, first: str) -> None:
    keys = (
        "--env",
        "AWS_ACCESS_KEY_ID=backup",
        "--env",
        "AWS_SECRET_ACCESS_KEY=only-for-this-test",
    )
    elsewhere = ("--name", "steg-rehearsal-elsewhere", "-p", "172.17.0.1:8055:8333")
    storage = ("server", "-dir=/data", "-volume.max=0", "-master.volumeSizeLimitMB=64", "-s3")
    run("docker", "run", "--detach", *elsewhere, *keys, STORAGE, *storage)
    body = {"email": "somebody@example.com", "password": "correct horse battery"}
    assert server.visit("/v1/auth/register", "POST", body).status_code == 201
    version = re.findall("^VERSION=(.*)$", (server.deploy / ".env").read_text(), re.MULTILINE)[0]

    status, output = server.script("backup.py")
    assert status == 0, output

    server.compose("down", "--volumes", "--timeout", "5")
    assert server.script("release.py", version)[0] == 0
    assert server.visit("/v1/auth/login", "POST", body).status_code == 401

    assert server.script("backup.py", "restore", "2026-01-01")[0] != 0  # And nothing breaks.
    status, output = server.script("backup.py", "restore", str(datetime.now(UTC).date()))
    assert status == 0, output
    assert server.visit("/v1/auth/login", "POST", body).status_code == 200
