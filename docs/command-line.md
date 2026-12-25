# On the command line

Everything around hidden messages works without the service, on your own computer. That is the right choice for
messages that nobody else may see, because then no server ever gets your password. You only need
[uv](https://docs.astral.sh/uv/).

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

[payload-format.md](payload-format.md) describes the exact format, and why it is that way.

## Limits

- PNG files must be 8-bit and not animated. JPEG files must be greyscale or colour, not CMYK. The limit is
  50 million pixels.
- Robust mode refuses some images. Large areas of pure red, green, blue, yellow, cyan or magenta leave no room
  for changes.
- JPEG files are saved without progressive or optimized encoding, which can make them somewhat larger.
