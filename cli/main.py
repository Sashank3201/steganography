"""Command-line interface to the engine."""

import math
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from engine import stego
from engine.detect import analysis
from engine.errors import StegError
from engine.stego import Mode

PASSWORD_VARIABLE = "STEG_PASSWORD"  # noqa: S105 - the variable's name, not a password

# Tracebacks must never print local variables: they would include passwords and messages.
app = typer.Typer(
    help="Hide encrypted messages in PNG and JPEG images.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)

InputImage = Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="PNG or JPEG image.")]
Force = Annotated[bool, typer.Option("--force", help="Replace the output file if it exists.")]


@contextmanager
def _errors_as_messages() -> Iterator[None]:
    try:
        yield
    except (StegError, OSError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from None


def _ask_password(*, confirm: bool) -> str:
    # There is no --password option: it would end up in shell history and process listings.
    from_environment = os.environ.get(PASSWORD_VARIABLE)
    if from_environment is not None:
        return from_environment
    answer: str = typer.prompt("Password", hide_input=True, confirmation_prompt=confirm, err=True)
    return answer


def _check_replaceable(path: Path, force: bool) -> None:
    if path.exists() and not force:
        raise FileExistsError(f"{path} already exists. Use --force to replace it.")


@app.command()
def embed(
    cover: InputImage,
    output: Annotated[Path, typer.Argument(dir_okay=False, help="Where to save the new image.")],
    message: Annotated[str | None, typer.Option("--message", "-m", help="Text to hide.")] = None,
    message_file: Annotated[
        typer.FileBinaryRead | None,
        typer.Option("--message-file", "-f", help="File to hide, or - to read a pipe."),
    ] = None,
    mode: Annotated[
        Mode,
        typer.Option(
            help="secret is hard to detect; robust survives JPEG recompression; "
            "plain holds the most but is easy to detect. The last two need a JPEG image."
        ),
    ] = Mode.SECRET,
    force: Force = False,
) -> None:
    """Hide an encrypted message in an image."""
    if message is not None and message_file is None:
        content = message.encode()
    elif message_file is not None and message is None:
        content = message_file.read()
    else:
        raise typer.BadParameter("Give either --message or --message-file.")
    with _errors_as_messages():
        _check_replaceable(output, force)
        image = stego.embed(cover.read_bytes(), content, _ask_password(confirm=True), mode)
        output.write_bytes(image)
    typer.echo(f"Hid {len(content)} bytes in {output}", err=True)


@app.command()
def extract(
    image: InputImage,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", dir_okay=False, help="Save here instead of printing."),
    ] = None,
    force: Force = False,
) -> None:
    """Recover a hidden message from an image."""
    with _errors_as_messages():
        if output is not None:
            _check_replaceable(output, force)
        message = stego.extract(image.read_bytes(), _ask_password(confirm=False))
        if output is not None:
            output.write_bytes(message)
        else:
            typer.echo(message, nl=sys.stdout.isatty())


@app.command()
def capacity(image: InputImage) -> None:
    """Show how many bytes fit in an image, for each mode."""
    with _errors_as_messages():
        sizes = stego.capacity(image.read_bytes())
        for mode in Mode:
            if mode in sizes:
                typer.echo(f"{mode}: {sizes[mode]} bytes")


@app.command()
def analyze(image: InputImage) -> None:
    """Look for traces of hidden data in an image."""
    with _errors_as_messages():
        report = analysis.analyze(image.read_bytes())

    def rounded_down(suspicion: float) -> float:
        return math.floor(suspicion * 1000) / 1000  # Never claim more certainty than there is.

    overall = rounded_down(report.suspicion)
    typer.echo(f"Suspicion: {overall:.1%}")
    typer.echo(f"{1 - overall:.1%} of clean photos look at least this suspicious.\n")
    for check in report.checks:
        shown = "?" if check.suspicion is None else f"{rounded_down(check.suspicion):.1%}"
        typer.echo(f"{shown:>6}  {check.name}: {check.finding}")
