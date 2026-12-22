# steg-platform

Hides encrypted messages inside images, in a way that can survive JPEG recompression. Built from scratch
in Python to learn how steganography, applied cryptography and their weaknesses work.

**Status:** phase 2 of 5. Messages can be hidden in PNG and JPEG files from the command line. Next come a
detector, and leak tracing behind an API. [progress.md](progress.md) records what happened in each phase.

## Quick start

You need [uv](https://docs.astral.sh/uv/).

```console
$ uv sync
$ uv run steg capacity photo.jpg
secret: 172949 bytes
robust: 40802 bytes
$ uv run steg embed photo.jpg stego.jpg --message "Meet at the usual place, 9pm" --mode robust
Password:
Repeat for confirmation:
Hid 28 bytes in stego.jpg
$ uv run steg extract stego.jpg
Password:
Meet at the usual place, 9pm
```

Use `--message-file` to hide a file and `--output` to save what comes out. Scripts can set
`STEG_PASSWORD` instead of answering the prompt.

## Two modes

| | Secret (default) | Robust |
| --- | --- | --- |
| Good for | Long messages that should go unnoticed | Short messages that must arrive |
| Works with | PNG and JPEG | JPEG |
| Survives recompression | No | Yes, every time down to quality 50 in our tests |
| How it works | Changes the last bit of colour values (PNG) or DCT coefficients (JPEG) | Moves DCT coefficients to even or odd multiples of a wide step (QIM), with Reed-Solomon error correction and up to 5 copies |

Robust mode tests its own promise: `embed` recompresses the finished image at quality 75, reads the
message back, and refuses to return an image that fails.

## What survives

How often a 28-byte message was fully recovered, from five tries on each of 12 photos and one text
document. The last column shows how many bits arrive wrong before error correction repairs them.

| Attack | Secret mode | Robust mode | Bits wrong before correction |
| --- | --- | --- | --- |
| JPEG quality 95 | 0% | 100% | 0.3% |
| JPEG quality 85 | 0% | 100% | 0.3% |
| JPEG quality 75 | 0% | 100% | 0.7% |
| JPEG quality 60 | 0% | 100% | 0.5% |
| JPEG quality 50 | 0% | 100% | 0.2% |
| JPEG quality 40 | 0% | 98% | 9.2% |
| JPEG quality 30 | 0% | 0% | 46.7% |
| Noise, strength 3 | 0% | 100% | 2.4% |
| Noise, strength 6 | 0% | 69% | 16.3% |
| Brightness +10% / -10% | 0% | 85% / 100% | 9.4% / 7.1% |
| Brightness +20% / -20% | 0% | 69% / 75% | 17.6% / 16.9% |
| Contrast +10% / -10% | 0% | 95% / 100% | 6.8% / 7.1% |
| Contrast +20% / -20% | 0% | 55% / 75% | 15.2% / 16.9% |
| Resize to 75% or 50% | 0% | 0% | - |
| Crop by 10% or 30% | 0% | 0% | - |

The changes are hard to see: robust images have a PSNR of 46.0 dB on average and 42.3 dB at worst, secret
ones 59.4 and 55.1 dB. To measure it yourself (it takes about half a minute):

```console
$ uv run --group bench python -m benchmarks.robustness
```

## How it works

1. Argon2id turns the password and a random salt into three independent keys.
2. AES-256-GCM encrypts the message, so a changed payload or a wrong password fails instead of returning
   nonsense.
3. The keys pick which places in the image carry the message, spread across the whole picture.
4. JPEG files are changed in their compressed form and never recompressed, so everything that is not used
   stays exactly as it was.

[docs/payload-format.md](docs/payload-format.md) has the exact layout and the reasons behind it.

## Known limits

- **Resizing and cropping destroy the message in both modes.** Many chat apps and social networks resize
  photos. Send the image as a file.
- **Robust mode is easy to detect.** It protects the message, not the fact that there is one. On a pure
  white page, faint marks can be seen when zooming in.
- **Robust mode refuses some images.** Large areas of pure red, green, blue, yellow, cyan or magenta leave
  no room for changes.
- **Long secret messages can be detected too.** Changing last bits leaves statistical traces that grow
  with the message.
- **Never publish the original image.** Comparing it with the copy shows what changed.
- PNG files must be 8-bit and not animated. JPEG files must be greyscale or colour, not CMYK. The limit
  is 50 million pixels.
- JPEG files are saved without progressive or optimized encoding, which can make them somewhat larger.

## Development

```console
$ uv run pre-commit install
$ uv run pytest --cov -n auto
$ uv run ruff check && uv run mypy
```

| Folder | What is in it |
| --- | --- |
| `engine/` | The library: encryption, error correction, image formats. No web or command-line code. |
| `cli/` | The `steg` command, a thin layer over the engine |
| `benchmarks/` | The attack test bench and the script behind the table above |
| `tests/` | Unit, property-based, robustness and corruption tests |
