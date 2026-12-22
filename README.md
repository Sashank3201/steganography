# steg-platform

Hides encrypted messages inside images. Built from scratch in Python to learn how steganography,
applied cryptography and their weaknesses work.

**Status:** phase 1 of 5. Messages can be hidden in PNG files from the command line. Next come JPEG
embedding that survives recompression, a detector, and leak tracing behind an API.

## Quick start

You need [uv](https://docs.astral.sh/uv/).

```console
$ uv sync
$ uv run steg capacity photo.png
4499947 bytes
$ uv run steg embed photo.png stego.png --message "Meet at the usual place, 9pm"
Password:
Repeat for confirmation:
Hid 28 bytes in stego.png
$ uv run steg extract stego.png
Password:
Meet at the usual place, 9pm
```

Use `--message-file` to hide a file and `--output` to save what comes out. Scripts can set
`STEG_PASSWORD` instead of answering the prompt.

## How it works

1. Argon2id turns the password and a random salt into three independent keys.
2. AES-256-GCM encrypts the message, so a changed image or a wrong password fails instead of
   returning nonsense.
3. The keys pick which colour values carry the message, spread across the whole image.
4. The last bit of each chosen value is replaced, which changes a colour by at most 1 out of 255.

[docs/payload-format.md](docs/payload-format.md) has the exact layout and the reasons behind it.

## Known limits

- **Any lossy save destroys the message.** That includes saving as JPEG, resizing, and most chat
  apps and social networks. Send the PNG as a file.
- **Long messages can be detected.** Replacing last bits leaves statistical traces that grow with the
  message. Encryption protects the content, not the fact that something is there.
- **Never publish the original image.** Comparing it with the copy shows which values changed.
- PNG only: 8-bit, not animated, up to 50 million pixels.

## Development

```console
$ uv run pre-commit install
$ uv run pytest --cov
$ uv run ruff check && uv run mypy
```

`engine/` is a plain library with no web or command-line code. `cli/` is a thin layer over it.
