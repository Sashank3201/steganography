# steg-platform

Hides encrypted messages inside images, can survive JPEG recompression, and comes with a detector that tries
to find them. Built from scratch in Python to learn how steganography, applied cryptography and their
weaknesses work.

**Status:** phase 3 of 5. The command line hides, reads and detects messages in PNG and JPEG files. Next
comes leak tracing behind an API. [progress.md](progress.md) records what happened in each phase.

## How long can a message get before it is noticed?

![Detection rate against message size for three hiding methods](docs/charts/detection.svg)

A detector gets a clean and an altered photo and has to pick the altered one. In a small photo of 512x320
pixels, the simple JPEG method (plain mode) gives itself away with the shortest message: the detector is
right 72% of the time for 16 bytes and 94% for 128. The PNG method is found in 75% of cases at half a
kilobyte. **Secret mode stays at a coin toss up to 512 bytes.** It refuses messages longer than about 930
bytes in such a photo, where the detector is right 58% of the time.

The detectors behind this chart are trained for exactly one method and one message size, which is the worst
case for the sender. [THREAT_MODEL.md](THREAT_MODEL.md) says what these numbers do not cover.

## How much does it change the picture?

![Image quality against message size for three hiding methods](docs/charts/quality.svg)

The changes are hard to see. At its limit, secret mode reaches about 55 dB (SSIM 0.9995). Robust mode
changes more: 43.6 dB on average and 41.8 dB at worst for a 28-byte message.

## Does it survive being saved again?

![Messages read back and wrong bits against JPEG quality](docs/charts/robustness.svg)

In robust mode, a 28-byte message came back from all 100 test photos after saving them again at quality 95
to 50, and from 99 of them at quality 40, where more than a tenth of the bits arrive wrong. About nine in
ten survive a 10% change in brightness or contrast. Resizing and cropping destroy the message.

Everything above comes from one command. The first run downloads 500 photos from the Open Images dataset
(CC BY 2.0, about 180 MB). It takes about 15 minutes, or three with `--photos 50`:

```console
$ uv run --group bench python -m benchmarks
```

## Quick start

You need [uv](https://docs.astral.sh/uv/).

```console
$ uv sync
$ uv run steg embed photo.jpg stego.jpg --message "Meet at the usual place, 9pm"
Password:
Repeat for confirmation:
Hid 28 bytes in stego.jpg
$ uv run steg extract stego.jpg
Password:
Meet at the usual place, 9pm
```

`steg analyze` looks for traces of hidden data, without a password:

```console
$ uv run steg analyze suspicious.png
Suspicion: 99.6%
0.4% of clean photos look at least this suspicious.

 99.8%  Weighted stego analysis: About 6% of the last bits look overwritten.
 77.5%  RS analysis: About 7% of the last bits look overwritten.
  0.0%  Chi-square test: The last bits cannot all be random.
```

For the same 500-byte message in the same JPEG photo, it reports 99.9% in plain mode but 13.3% in secret mode.
The clean photo gets 12.7%.

`steg capacity` shows how much fits. Use `--message-file` to hide a file and `--output` to save what comes
out. Scripts can set `STEG_PASSWORD` instead of answering the prompt.

## Three modes

| | Secret (default) | Robust | Plain |
| --- | --- | --- | --- |
| Good for | Messages that should go unnoticed | Short messages that must arrive | Comparison |
| Works with | PNG and JPEG | JPEG | JPEG |
| Survives recompression | No | Yes | No |
| How it works in a JPEG | Changes DCT coefficients where it is least noticeable, chosen with a syndrome-trellis code | Moves DCT coefficients to even or odd multiples of a wide step (QIM), with Reed-Solomon error correction and up to 5 copies | Overwrites the last bits of DCT coefficients (JSteg) |

Robust mode tests its own promise: `embed` recompresses the finished image at quality 75, reads the message
back, and refuses to return an image that fails.

## How it works

1. Argon2id turns the password and a random salt into three independent keys.
2. AES-256-GCM encrypts the message, so a changed payload or a wrong password fails instead of returning
   nonsense.
3. The keys pick which places in the image can carry the message, spread across the whole picture.
4. JPEG files are changed in their compressed form and never recompressed, so everything that is not used
   stays exactly as it was.

More in [docs/payload-format.md](docs/payload-format.md) (the exact format, and why it is that way) and
[THREAT_MODEL.md](THREAT_MODEL.md) (what is protected against whom, and what is not).

## Known limits

- **Resizing and cropping destroy the message in every mode.** Many chat apps and social networks resize
  photos. Send the image as a file.
- **Robust mode is easy to detect.** It protects the message, not the fact that there is one. On a pure
  white page, faint marks can be seen when zooming in.
- **Robust mode refuses some images.** Large areas of pure red, green, blue, yellow, cyan or magenta leave
  no room for changes.
- **Never publish the original image.** Comparing it with the copy shows what changed.
- **The detector was trained on photos.** Drawings and screenshots can look suspicious without hiding
  anything, and a high suspicion is never proof.
- PNG files must be 8-bit and not animated. JPEG files must be greyscale or colour, not CMYK. The limit is
  50 million pixels.
- JPEG files are saved without progressive or optimized encoding, which can make them somewhat larger.

## Development

```console
$ uv run pre-commit install
$ uv run --group bench pytest --cov -n auto
$ uv run ruff check && uv run mypy
```

| Folder | What is in it |
| --- | --- |
| `engine/` | The library: encryption, error correction, image formats, detector. No web or command-line code. |
| `cli/` | The `steg` command, a thin layer over the engine |
| `benchmarks/` | The scripts behind every number and chart above, and the training of the detector |
| `tests/` | Unit, property-based, robustness and corruption tests |
