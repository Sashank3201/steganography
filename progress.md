# Progress log

What happened in each phase: what was built, why it was built that way, what went wrong, and what was
measured. Updated at the end of every phase.

| Phase | Goal | Status | Exit check |
| --- | --- | --- | --- |
| 1. Foundations | Hide an encrypted message in a PNG | Done, 22 Dec 2026 | Passed |
| 2. JPEG and robustness | Make a message survive JPEG recompression | Done, 22 Dec 2026 | Passed |
| 3. Detector and benchmarks | Find hidden messages, measure how visible they are | Next | |
| 4. Backend and leak tracing | An API that finds out who leaked an image | | |
| 5. Hardening and launch | Fuzzing, monitoring, web page, live demo | | |

---

## Phase 1: Foundations and PNG

**Exit check:** the command line hides and recovers an encrypted message in a PNG, and a wrong password
fails cleanly. **Passed.**

### What was built

| Part | What it does |
| --- | --- |
| `engine/crypto.py` | Turns a password into keys, and uses the keys to choose where bits are hidden |
| `engine/payload.py` | Encrypts the message and lays out the hidden bytes |
| `engine/carriers/png_lsb.py` | Reads and changes the last bit of a PNG's colour values |
| `cli/main.py` | The `steg embed`, `extract` and `capacity` commands |
| Tooling | Ruff, mypy (strict), pytest, Hypothesis, pre-commit hooks, GitHub Actions |

### Decisions, and why

- **Three keys from one password.** Argon2id makes one master key. HKDF splits it into a key for
  encryption and two for choosing positions, so that no key has two jobs.
- **Positions come from AES in counter mode, not from NumPy's random generators.** Those are predictable,
  and NumPy may change their output between versions, which would make old messages unreadable.
- **No `--password` option.** It would end up in shell history and in the list of running processes. The
  program asks for the password or reads `STEG_PASSWORD`.
- **Passwords need at least 12 characters,** because anyone holding the image can guess offline.

### What changed from the plan

The planned payload format could not have worked as written:

1. **The salt was hidden at positions that can only be found with the salt.** It now sits at public
   positions, which is safe because a salt is not secret.
2. **There was no message length,** so extraction could not know where to stop. The header now has one.
3. **The "STEG" marker** moved to secret positions. At a fixed place it would give the message away.

### Problems found, and how they were solved

| Problem | How it was found | Solution |
| --- | --- | --- |
| The tests took 61 seconds, because every choice of positions drew 131,072 random numbers | Running the tests | Draw only as many as needed: 1.9 seconds |
| Two kinds of broken PNG crashed the program inside the Pillow library | Feeding it corrupted files with repaired checksums | Treat any failure while decoding as a damaged file |
| The oldest Typer version the project claimed to support did not work | Running the tests with the lowest allowed versions | Raise the minimum version |
| Tests passed locally but failed on GitHub, where output is coloured | The first CI run | Compare the text without colour codes |

### Measured

- 76 tests, all lines of code covered.
- About 490,000 corrupted PNG files after the fix, no crash.
- A separate decoder, written only from the format description, recovers the message.
- In a 12-megapixel image, a 28-byte message changes 323 of 36 million colour values, each by 1.
- One JPEG save destroys the message. This is what phase 2 solves.

---

## Phase 2: JPEG embedding and robustness

**Exit check:** a message hidden in robust mode is fully recovered after recompression at quality 75.
**Passed**, on all 13 sample pictures with five tries each. It also holds for every quality tested down to 50.

### What was built

| Part | What it does |
| --- | --- |
| `engine/carriers/jpeg_file.py` | Reads and writes a JPEG's stored numbers without recompressing it |
| `engine/carriers/jpeg_dct.py` | Two ways to hide bits in them: JSteg for secret mode, QIM for robust mode |
| `engine/ecc/reed_solomon.py` | Reed-Solomon error correction, written from scratch |
| `engine/ecc/coding.py` | Interleaving and repetition on top of it |
| `engine/stego.py` | The front door: one `embed`, `extract` and `capacity` for every format and mode |
| `benchmarks/` | The attack test bench: recompression, noise, brightness, contrast, resizing, cropping |
| `cli/main.py` | A new `--mode` option; `capacity` now lists every mode |

### The ideas, in simple words

**Why does JPEG destroy the PNG method?** JPEG does not store pixels. It splits the picture into 8x8
blocks, describes each block as a mix of 64 wave patterns, divides the strength of each pattern by a
*step*, and rounds. The last bit of a pixel is far smaller than what gets rounded away. So the message has
to go into the rounded numbers themselves, the DCT coefficients.

**Secret mode (JSteg)** changes the last bit of those numbers. It holds a lot and is hard to see, but the
next recompression rounds everything again and the message is gone.

**Robust mode (QIM)** pushes a number to an even multiple of a wide spacing for a 0, or an odd multiple
for a 1. Recompression moves the number a little, but it stays closest to the same multiple.

```
spacing 14:   0 ....... 14 ....... 28 ....... 42
meaning:      0          1          0          1
stored 14, recompressed to 11 or 17: still closest to 14, still a 1
```

**Reed-Solomon** adds 32 extra bytes to up to 223 bytes of data. Any 16 wrong bytes can then be found and
repaired. **Interleaving** deals neighbouring bytes out to different codewords, like cards to players, so
that a damaged spot costs each codeword a little and none of them everything.

**Repetition with averaging.** Each bit is stored up to five times. A copy does not just say 0 or 1 but
how sure it is, so two clear copies can outvote three doubtful ones.

### Decisions, and why

Settings were chosen by measuring, not by guessing:

- **Which numbers to change, and how far?** Three groups of frequencies and four spacings were tried on 11
  photos. Six middle frequencies, with the steps of the standard quality-50 table as spacing, gave the
  best balance: 40.6 dB on average even when every slot is used, and 0.1% wrong bits after quality 50.
- **Five copies, not more.** With 5, 9 and 15 copies the message survived recompression equally well, but
  the image quality fell from 45.8 to 43.4 to 41.5 dB.
- **Robust mode tests its own promise.** Before returning an image, `embed` recompresses it at quality 75
  and reads the message back. If that fails, it says so instead of handing out an image that would
  disappoint later.
- **Our own Reed-Solomon code instead of the library.** The plan was to start with the library and replace
  it. The library is now only used in tests, to check every byte our code produces.
- **Extraction finds out the mode by itself.** It tries robust mode first, because its error correction
  tells at once that there is nothing to find, without the slow key derivation.

### Problems found, and how they were solved

| Problem | How it was found | Solution |
| --- | --- | --- |
| `jpeglib` is not safe with untrusted files. A tiny file that claimed to be 65,500 pixels wide used up all memory, and more than 50 metadata segments overflow an array | Reading its source code, then trying it | Our own strict parser runs first. It checks the size, removes the metadata, and puts it back afterwards |
| `jpeglib` renumbers the colour components, which would mark files as its work | Comparing files byte by byte | Make it copy the original numbers. An unchanged file now comes back bit for bit |
| On white pages, 38% of the bits were wrong after quality 75. White cannot get brighter, so half of the pattern was cut off | Testing a text document, not only photos | Darken the affected blocks slightly to make room: about 6% wrong, which error correction repairs |
| That darkening was visible as faint smudges | Looking at the picture, although 40.8 dB sounded fine | Half the darkening protects just as well, and the same document reaches 44.6 dB |
| Originals that were already compressed to quality 65 lost 25 to 28% of the bits at quality 75, because their steps were too coarse | Testing covers of different quality | Split those steps into finer ones, which does not change the picture: about 1% wrong |
| A file cut in half was accepted, because the parser added the missing end itself | A test with a cut file | A missing end now counts as damage |
| The benchmark gave different results on each run | Running it twice | Five tries per picture. This also showed that quality 40 works in 98% of cases, not in all |

One planned safety check was removed again: decoding every file with Pillow first. Fuzzing with and without
it gave the same result, so it only cost time.

### Measured

How often a 28-byte message is fully recovered, from five tries on each of 13 pictures:

| Attack | Robust mode | Bits wrong before correction |
| --- | --- | --- |
| JPEG quality 95 to 50 | 100% | up to 0.7% |
| JPEG quality 40 | 98% | 9.2% |
| JPEG quality 30 | 0% | 46.7% |
| Light noise | 100% | 2.4% |
| Strong noise | 69% | 16.3% |
| Brightness or contrast changed by 10% | 85 to 100% | 6.8 to 9.4% |
| Brightness or contrast changed by 20% | 55 to 75% | 15.2 to 17.6% |
| Resizing or cropping | 0% | |

Secret mode survives none of these, as intended.

- **Image quality (PSNR):** robust 46.0 dB on average and 42.3 at worst, secret 59.4 and 55.1.
- **Speed:** hiding a message in a 12-megapixel photo takes 0.9 seconds in secret mode and 1.4 in robust
  mode; reading it takes 0.7.
- **Tests:** 233, covering all lines of code. They also pass with the oldest supported library versions.
- **Reed-Solomon:** agrees with the `reedsolo` library on about 40,000 codewords, including 11,000 that are
  too damaged to repair.
- **Corrupted files:** about 111,000 broken JPEGs, no crash and nothing left behind on disk.
- **Format:** a separate decoder, written only from the format description, reads both modes.

### Known limits

- Resizing and cropping destroy the message.
- Robust mode is easy to detect, and on a pure white page faint marks show when zooming in.
- Pictures dominated by pure red, green, blue, yellow, cyan or magenta are refused in robust mode, for the
  same reason that white pages failed at first. Making room there would have to look at each colour.
- JPEG files are saved without progressive or optimized encoding. One progressive photo grew by 14%.

### Notes for the next phases

- **Phase 3:** the planned chart compares LSB, plain DCT and an *adaptive* DCT method that prefers busy
  areas of the picture. The adaptive method is not built yet. It was never on the phase 2 list.
- **Phase 4:** leak tracing has the original image, so it can undo resizing, cropping, and brightness
  changes before reading a mark. That removes most of the failures in the table above.
- **Phase 4:** a file can claim up to 50 megapixels while being tiny. Reading one takes half a gigabyte
  of memory or more, which the workers' limits have to allow for.
- **Phase 5:** `jpeglib` has no ready-made build for Linux on ARM, so a server with an ARM processor would
  have to compile it.
