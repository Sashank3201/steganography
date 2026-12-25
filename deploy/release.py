"""Put a version of this project live without interrupting anybody. Runs on the server.

GitHub calls this over SSH when a version has passed all tests. By hand: python3 release.py COMMIT

The new version starts next to the old one, and only when it is healthy does the old one stop. If
anything goes wrong, the old version stays or comes back, and the release counts as failed.
"""

import contextlib
import fcntl
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / ".env"
LOG = HERE / "release.log"
SECONDS_TO_GET_HEALTHY = 120


class ReleaseError(Exception):
    """This version does not work."""


def main() -> None:
    by_github = os.environ.get("SSH_ORIGINAL_COMMAND")
    commit = by_github or " ".join(sys.argv[1:])
    if not re.fullmatch("[0-9a-f]{40}", commit):
        sys.exit("Usage: release.py COMMIT, with all 40 characters of its name")
    signal.signal(signal.SIGHUP, signal.SIG_IGN)  # Finish even if the connection breaks.
    with (HERE / ".release-lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # Never two at the same time.
        try:
            log_in_to_registry()
            release(commit, only_forward=bool(by_github))
        except ReleaseError as error:
            say(f"Failed: {error}")
            sys.exit(1)


def log_in_to_registry() -> None:
    """GitHub sends a password that is only valid until its job ends."""
    if not sys.stdin.isatty() and (password := sys.stdin.read().strip()):
        run("docker", "login", "ghcr.io", "--username", "github", "--password-stdin", text=password)


def release(commit: str, only_forward: bool) -> None:
    # GitHub hands out every commit that anybody ever pushed to a copy of the repository, so make
    # sure that this one is really part of ours.
    run("git", "fetch", "--quiet", "origin", "HEAD")
    if not is_part_of(commit, "FETCH_HEAD"):
        raise ReleaseError("This commit is not part of the main branch.")

    before = settings().get("VERSION")
    if only_forward and before and before != commit and is_part_of(commit, before):
        say("A newer version is live already.")
        return
    try:
        go_live(commit)
    except ReleaseError as error:
        if not before:
            raise
        say(f"Version {commit[:7]} does not work, so {before[:7]} comes back.")
        go_live(before)
        raise ReleaseError(f"{error}\nVersion {before[:7]} is still live.") from error
    say(f"Version {commit[:7]} is live.")
    remove_old_versions(keep=(commit, before))


def go_live(commit: str) -> None:
    run("git", "checkout", "--quiet", "--force", "--detach", commit)
    # The web server keeps its image unless something in it has changed, so it need not restart.
    web = run("git", "log", "-1", "--format=%H", "--", "web.Dockerfile")
    remember(VERSION=commit, WEB_VERSION=web)

    say(f"Fetching version {commit[:7]}")
    compose("pull", "--quiet", "--policy", "missing", "api", "web")
    compose("up", "--detach", "--wait", "database", "queue", "storage")
    say("Updating the database")
    compose("run", "--rm", "--no-TTY", "setup")
    for service in ("api", "worker"):
        replace(service)
    # Two web servers cannot share one port. If this one really needs a new image, its door is shut
    # for half a second, so it must not wait for anybody else in that time.
    compose("up", "--detach", "--no-deps", "web")
    say("Starting the rest")
    compose("up", "--detach", "--wait", "--remove-orphans")
    visit(settings()["SITE"])
    send_visitors_to("api")
    # These, too, only notice new settings when they are told.
    compose("kill", "--signal", "HUP", "prometheus", "alertmanager")
    visit(settings()["SITE"])


def replace(service: str) -> None:
    """Start new containers next to the old ones, and stop the old ones when the new are healthy."""
    old = compose("ps", "--quiet", service).split()
    if not old:
        return
    say(f"Replacing the {service}")
    number = f"{service}={2 * len(old)}"
    compose("up", "--detach", "--no-deps", "--no-recreate", "--scale", number, service)
    new = [name for name in compose("ps", "--quiet", service).split() if name not in old]
    try:
        wait_until_healthy(new)
    except ReleaseError:
        run("docker", "rm", "--force", *new)
        raise
    if service == "api":
        # While it stops, the old API still accepts connections for a moment, but it does not answer
        # them anymore. So nobody may be sent there from now on.
        send_visitors_to(*(name[:12] for name in new))
    run("docker", "stop", *old)  # Lets them finish what they are doing.
    run("docker", "rm", *old)


def send_visitors_to(*hosts: str) -> None:
    """Tell the web server who answers for the API. What is already on its way may finish."""
    path = HERE / "caddy" / "Caddyfile"
    names = " ".join(f"{host}:8000" for host in hosts)
    path.write_text(re.sub(r"reverse_proxy .* {", f"reverse_proxy {names} {{", path.read_text()))
    compose("kill", "--signal", "USR1", "web")  # Caddy reads its settings again without a break.
    time.sleep(1)


def wait_until_healthy(containers: list[str]) -> None:
    form = "{{.State.Health.Status}} {{.RestartCount}}"
    for _ in range(SECONDS_TO_GET_HEALTHY):
        states = run("docker", "inspect", "--format", form, *containers).splitlines()
        if all(state == "healthy 0" for state in states):
            return
        if any(state.startswith("unhealthy") or not state.endswith(" 0") for state in states):
            break  # It crashes when it starts, or it does not answer.
        time.sleep(1)
    raise ReleaseError("It does not get healthy.")


def remove_old_versions(keep: tuple[str | None, ...]) -> None:
    """Free the disk. A version takes almost a gigabyte, so only the one before this may stay."""
    image = compose("ps", "--format", "{{.Image}}", "api").rpartition(":")[0]
    for version in run("docker", "image", "ls", "--format", "{{.Tag}}", image).split():
        if version not in keep:
            run("docker", "image", "rm", f"{image}:{version}")


def visit(site: str) -> None:
    """Look at the page like a visitor would. The very first certificate takes a moment."""
    patience = ("--max-time", "10", "--retry", "30", "--retry-delay", "2", "--retry-all-errors")
    here = ("--resolve", f"{site}:443:127.0.0.1")
    run("curl", "--silent", "--show-error", "--fail", *patience, *here, f"https://{site}/healthz")


def is_part_of(commit: str, branch: str) -> bool:
    command = ["git", "merge-base", "--is-ancestor", commit, branch]
    return subprocess.run(command, cwd=HERE, capture_output=True, check=False).returncode == 0


def settings() -> dict[str, str]:
    return dict(re.findall(r"^(\w+)=(.*)$", SETTINGS.read_text(), re.MULTILINE))


def remember(**changes: str) -> None:
    """Write new values into the settings, in one step, so that the file is never incomplete."""
    text = SETTINGS.read_text()
    for name, value in changes.items():
        line = f"{name}={value}\n"
        text, found = re.subn(rf"^{name}=.*\n", line, text, flags=re.MULTILINE)
        text += "" if found else line
    draft = SETTINGS.with_name(".env.new")
    draft.touch(mode=0o600)
    draft.write_text(text)
    draft.replace(SETTINGS)


def compose(*arguments: str) -> str:
    return run("docker", "compose", *arguments)


def run(*command: str, text: str = "") -> str:
    done = subprocess.run(
        command, cwd=HERE, input=text, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        # Everybody can read what GitHub shows, but this may name visitors. So it stays here.
        with LOG.open("a") as log:
            log.write(f"{time.ctime()} {' '.join(command)}\n{done.stdout}{done.stderr}\n")
        raise ReleaseError(f'"{" ".join(command[:3])}" failed. {LOG} on the server says why.')
    return done.stdout.strip()


def say(message: str) -> None:
    with LOG.open("a") as log:
        log.write(f"{time.ctime()} {message}\n")
    with contextlib.suppress(OSError):  # If nobody listens anymore, finish the release anyway.
        print(message, flush=True)


if __name__ == "__main__":
    main()
