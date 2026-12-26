# Progress log

What happened in each phase: what was built, why it was built that way, what went wrong, and what was
measured. Updated at the end of every phase.

| Phase | Goal | Status | Exit check |
| --- | --- | --- | --- |
| 1. Foundations | Hide an encrypted message in a PNG | Done, 22 Dec 2026 | Passed |
| 2. JPEG and robustness | Make a message survive JPEG recompression | Done, 22 Dec 2026 | Passed |
| 3. Detector and benchmarks | Find hidden messages, measure how visible they are | Done, 24 Dec 2026 | Passed |
| 4. Backend and leak tracing | An API that finds out who leaked an image | Done, 24 Dec 2026 | Passed |
| 5. Hardening and launch | Fuzzing, monitoring, web page, live demo | Done, 25 Dec 2026 | Passed |
| After the plan: a better page | Show the invisible, and need no internet | Done, 26 Dec 2026 | |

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

---

## Phase 3: Detector and benchmarks

**Exit check:** the benchmarks rerun from one command and produce the charts for the README. **Passed:**
`uv run --group bench python -m benchmarks`

### What was built

| Part | What it does |
| --- | --- |
| `engine/detect/statistics.py` | Three attacks on PNG files that need no training: chi-square, RS analysis, weighted stego |
| `engine/detect/features.py` | Turns a JPEG into about 3,000 numbers that show traces of hidden data |
| `engine/detect/models.py`, `analysis.py` | The trained detectors, and `analyze()`, which combines all checks into one answer |
| `engine/ecc/trellis.py` | A syndrome-trellis code, which lets the sender choose which places to change |
| `engine/carriers/jpeg_dct.py` | The adaptive method, which knows how noticeable each change would be |
| `benchmarks/` | Detection, image quality, capacity and robustness on real photos, the charts, and the training |
| `cli/main.py` | The new command `steg analyze` |
| `THREAT_MODEL.md` | What is protected against whom, how that was checked, and what does not hold |

Secret mode in JPEG files now uses the adaptive method. The simple JSteg method from phase 2 is still there
as `--mode plain`, for comparison and so that older images stay readable.

### The ideas, in simple words

**How can you find something invisible?** Hiding data does not change what a picture looks like, but it
changes its statistics. Overwriting a last bit turns 6 into 7 or 7 into 6, but never 7 into 8. In a clean
photo there is no such preference. Over a hundred thousand pixels, even a slight one shows.

**What is AUC?** Show the detector a clean and an altered photo and ask which one is altered. The AUC is how
often it is right. 0.5 is a coin toss, 1.0 is always right.

**Why does the adaptive method work?** A changed value disappears in leaves or gravel but stands out in a
clear sky. So every change gets a price: low in busy areas, high in calm ones. In a test photo that is half
sky, the sky is not touched at all.

**But how does the receiver know where to look?** It does not have to. Each message bit is the combination
of many places, in a pattern both sides know. A huge number of different changes give the same message, so
the sender can take the cheapest one. Finding it works like a navigation system: it is the shortest path
through a network with 256 lanes.

**Why is 99% accuracy not enough?** If one photo in 10,000 carries a message, a detector that is wrong about
1% of clean photos raises 100 false alarms for every photo it finds. That is why `steg analyze` says how
many clean photos look as suspicious, and never "this image hides something".

### Decisions, and why

- **The headline chart shows the strongest attacker, not our own command.** Its detectors are trained for
  exactly one method and one message size. Anything weaker would make the hiding methods look better than
  they are.
- **The shipped detector is more careful than that.** It has to work on any photo, so it was trained on
  photos with three different histories: halved, saved as JPEG twice, and at their original size. That
  costs some accuracy and avoids most false alarms.
- **Two kinds of JPEG detectors.** Gradient boosting on value statistics is best against JSteg. A linear
  model on 2,800 filter responses is best against the adaptive method. Neither can replace the other.
- **Training and testing never share a photo.** The first 500 photos are only for testing, the next 800
  only for training. A photo's clean and altered versions always stay together. A test makes sure of it.
- **Models are stored as plain numbers.** The usual pickle files can contain code that runs when they are
  loaded, and break with other library versions. Applying the models takes a few lines of NumPy.
- **Secret mode refuses long messages.** The limit is 0.15 bits per nonzero coefficient, about 930 bytes in
  a photo of 512x320 pixels. There, the strongest detector is right 58% of the time. At twice that size it
  is 75%.

### What changed from the plan

- **A different photo set.** BOSSbase and ALASKA2 could not be downloaded here. Open Images (CC BY 2.0) has
  thousands of high-quality photos. Halving their size removes the traces of their original compression.
  The robustness benchmark from phase 2 now uses 100 of them instead of 13 sample pictures.
- **A third statistical attack.** The plan named chi-square and RS analysis. Weighted stego analysis takes
  only a few more lines and is clearly better than both, so the PNG method gets a fair opponent.
- **The adaptive method was missing from the plan's checklists,** although the headline chart needs it.

### Problems found, and how they were solved

| Problem | How it was found | Solution |
| --- | --- | --- |
| The first detector hardly saw the adaptive method, which looked like a great result | Attacking it again with a stronger, published set of features | It was found with 0.79 instead of 0.66, so the stronger features are part of the detector now |
| Boosted trees did worse than a simple linear model | Comparing both on the same data | Trees are bad at noticing differences between two numbers. Given the differences directly, they won: 0.58 became 0.73 for the smallest messages |
| Two out of three innocent photos were accused if they had been saved as JPEG twice | Testing on such photos on purpose | Train on both kinds: 5 to 6% false alarms at a threshold of 5% |
| Untouched photos from the web still gave 11% false alarms, and 24% around quality 75 | Testing on the files exactly as they came from the web, not only on prepared ones | Train on photos at their original size, too, and add a detector for very high qualities: 3% overall, and 9% around quality 75 |
| Photos saved twice at qualities like 83 or 93 still gave 11% false alarms | A benchmark table that did not match the promise of 5% | Each detector only knew one quality. Now it learns the whole range it is responsible for: 12.5% became 2.2% in a trial |
| Some message bits were forced into empty sky, at hundreds of millions of times the normal cost | Comparing the trellis code with the theoretical minimum | Visit the places in jumps across the whole picture |
| Weighted stego analysis was far off for a drawn test picture | A test with a synthetic picture | It trusted its guess next to thin lines. Looking at all eight neighbours fixed this and also helped on real photos: 0.73 became 0.77 |
| The same method gave nonsense for a page of text: minus 10,600% | Trying a document | It now knows its margin of error, and says "cannot tell" if that is too large |
| A clean PNG photo got 98% suspicion, although every single check found it clean | Trying the finished command by hand | The chi-square test compared one tiny chance with other tiny chances. A clear no now counts as zero |
| 99.96% was shown as "100.0%" | The same | Percentages are rounded down, so that the output never claims certainty |
| A blank white JPEG would have counted as a robust message, because nothing but zeros is a valid codeword | Thinking through the edge cases, then a test | A salt of only zeros does not count |
| A test from phase 1 failed in 8% of all runs, and nobody had noticed | One failure that did not come back, then repeating every random test hundreds of times | A changed pixel can hit the format's version number. The error message now names both possible reasons, and the test allows for it |
| Filling a 12-megapixel photo took 22 seconds | Timing it | Reuse memory in the innermost loop: 11 seconds |

### Measured

How often the best detector picks the altered photo out of a clean and an altered one. 500 photos of 512x320
pixels, with detectors trained for exactly one method and message size:

| Message | PNG | JPEG, secret mode | JPEG, plain mode |
| --- | --- | --- | --- |
| 16 bytes | | | 72% |
| 128 bytes | 60% | 51% | 94% |
| 512 bytes | 75% | 52% | 100% |
| 1,024 bytes | 86% | 59% | 100% |
| 2,048 bytes | 94% | 75% | 100% |
| 4,096 bytes | 99% | 96% | |

The three attacks on PNG files compared. The first column is the share of last bits that carry data:

| Last bits used | Chi-square | RS analysis | Weighted stego |
| --- | --- | --- | --- |
| 0.9% | 50% | 59% | 75% |
| 3.4% | 51% | 75% | 94% |
| 13% | 56% | 95% | 100% |

How often `steg analyze` gives innocent photos a suspicion of 95% or more. It should be 5%:

| Innocent photo | Suspicion of 95% or more |
| --- | --- |
| PNG | 5.2% |
| PNG that was a JPEG before | 5.0% |
| JPEG saved once | 5.2% |
| JPEG saved twice | 4.0% |
| JPEG exactly as it was on the web | 2.8% |

- **Image quality:** secret mode reaches about 55 dB (SSIM 0.9995) at its limit, robust mode 43.6 dB on
  average and 41.8 at worst.
- **Capacity in a typical photo of 512x320 pixels:** PNG 61,387 bytes, plain mode 5,646, secret mode 927.
- **Robust mode on 100 photos:** every message came back after quality 95 to 50, 99% after quality 40, none
  after quality 30. With 10% more or less brightness or contrast, 88 to 93% came back.
- **The trellis code** pays about 20% more than the theoretical minimum. On small examples, a brute-force
  search never found a cheaper solution.
- **Tests:** 406, covering all lines of code.
- **Corrupted files:** about 1,500 random and damaged pictures through every mode and all detectors. This
  found one crash, for pictures of 16x16 pixels, which is fixed.
- **Format:** a separate decoder, written only from the format description, reads the new secret mode.

### Known limits

- Better detectors exist. Deep neural networks trained on many thousands of photos see more than these.
- All numbers are for photos of 512x320 pixels. At the same rate, larger photos are easier to judge.
- The detector was trained on photos. Drawings, screenshots and scanned pages can look suspicious.
- The method for PNG files is still the simple one from phase 1. It is there as the learning baseline.

### Notes for the next phases

- **Phase 4:** the `analyze` endpoint can call `engine.detect.analysis.analyze` directly. A 12-megapixel
  photo takes about 15 seconds, so it belongs in a background job.
- **Phase 4:** the trace success rate should be measured on the same photo set, with `benchmarks/attacks.py`.

---

## Phase 4: Backend service and leak tracing

**Exit check:** through the API alone, you can create a campaign, recompress and crop one copy, and trace it to
the right recipient. **Passed.** `examples/trace_a_leak.py` does exactly that, and GitHub runs it against the
complete system after every push.

### What was built

| Part | What it does |
| --- | --- |
| `engine/watermark/marks.py` | Makes a copy for every recipient, each with an invisible pattern of its own |
| `engine/watermark/alignment.py`, `features.py` | Lay a cropped, resized or tilted leak over the original |
| `engine/watermark/tracing.py` | Scores every recipient and works out the risk of blaming somebody by accident |
| `service/api/` | Accounts, API keys, files, jobs, campaigns and the audit log |
| `service/worker/` | Runs the engine in the background, and cleans up every minute |
| `service/db/` | Nine tables and their first migration |
| `deploy/`, `compose.yaml` | Start everything with one command: API, workers, PostgreSQL, Redis and file storage |
| `benchmarks/tracing.py` | Measures which kinds of editing a mark survives |

### Decisions, and why

- **The database decides, the queue only wakes up workers.** A job is saved before it is queued, and a worker
  has to win it in the database before starting. Lost or repeated messages therefore do no harm.
- **Passwords and messages are never stored.** They wait for a worker in Redis, encrypted and only in memory.
  Reading them deletes them.
- **A separate key for every campaign,** encrypted with a master key that is not in the database. A stolen
  database is useless for removing marks.
- **Workers are locked in.** They open images from strangers, so they have no internet, no root rights and no
  writable disk.
- **A file is on record before it is stored,** with a date for its deletion. Whatever fails in between, no
  confidential image is left behind.
- **The answer for other people's things is "not found".** Even "forbidden" would reveal that something exists.
- **The tests use a real database, queue and storage.** Imitations would not have shown how PostgreSQL makes two
  identical requests wait for each other.

### What changed from the plan

1. **SeaweedFS instead of MinIO.** The free version of MinIO was archived in April 2026 and gets no more security
   fixes. Its image is no longer on Docker Hub, so the planned setup would not even have started. Both speak the
   S3 protocol, so the code does not notice the difference.
2. **Marks are added, not quantized (QIM).** The plan wanted QIM, like in robust mode. But the service has the
   original and can subtract it. Compared on the same photos at the same quality, more of an added pattern
   survives: 73 instead of 41 after saving at quality 30.
3. **No "61 of 64 bits recovered".** Two random 64-bit marks agree in about half of their bits, so innocent
   recipients would look half guilty. Every recipient now has a sequence of thousands of signs instead.
4. **People who blend their copies are found, too.** The plan had this as a possible extra. It came for free with
   the long sequences.
5. **A ninth table** remembers answered requests, so that a repeated request does not start a second job.
6. **No webhooks.** Clients ask for the state of a job. Calling addresses that users choose would need a defence of
   its own, because they could point into the internal network.

### Problems found, and how they were solved

| Problem | How it was found | Solution |
| --- | --- | --- |
| One colour PNG of 50 megapixels needed more than 15 GB to analyze. A tiny file could have brought down the service | Running the largest allowed images through every job | The detector looks at four windows of large images: 0.6 GB and two seconds |
| Leaks of text pages could not be lined up at all | Trying documents, not only photos | The clearest features were all single letters. Now there are some of every size |
| Marks were visible beside a glass on a white table | Looking at enlarged copies | A limit on the strength. Before, empty pictures got the whole mark in their few busy places |
| Marks showed in the sky around a plane's tail | The same | The calmest quarter of a block decides how much it can take |
| A test never finished, but only together with others | The whole suite suddenly timed out | OpenCV's threads do not survive copying a process. They are now switched off before that. It could have hit the workers, too |
| The file storage opened ports without any password | Listing its open ports | Only the protected port is reachable from outside its container |
| One attacker could lock somebody out by using up their login attempts | Reading my own code | More attempts per account than per address, and a test |
| Loading a campaign asked the database once for every recipient | Counting the queries | One query for all of them, and a test |
| That test passed even without the fix | Running it against the old code | All test recipients had shared one file |
| Marked copies can be larger than their original, so a leaked one could have been too large to upload | Tracing the largest PNG | Leaks may be twice as large as other uploads |
| The benchmark used 12 GB of memory | The system stopped it | It kept 20 full copies of a large photo. Now it keeps a running total |

### Measured

How often a leak was traced to the right one of 20 recipients. Whenever that failed, nobody was named at all.

| What happened to the copy | 100 photos | 12 pages of text |
| --- | --- | --- |
| Saved at JPEG quality 95 to 30 | 100% | 100% |
| Noise, brightness or contrast changed by up to 20% | 100% | 100% |
| Cropped by 10%, 30% or 50% | 100% | 100% |
| Shrunk to 75% or 50% | 100% | 100% |
| Shrunk to 25% | 99% | 58% |
| Screenshot, simulated photo of a screen, rotated by 3 degrees | 100% | 100% |
| Denoised | 99% | 100% |
| Bent by up to 2 pixels | 100% | 92% |
| Cropped by 30%, shrunk to 50%, quality 50 | 98% | 100% |

- **Blended copies of 2, 5, 10 and 20 people:** everybody was named, for all 100 photos.
- **Wrong names in 3,920 traces:** none. The highest score of a million innocent recipients was 4.6. Naming one of
  20 takes 5.8.
- **Image quality of the copies:** 45.9 dB on average and 45.6 at worst, SSIM 0.994. Files grow by 4%.
- **Speed:** a copy of a 12-megapixel photo takes 0.7 seconds, and tracing a leak among 100 recipients takes 4.
  The whole demo, from creating an account to the name of the leaker, takes about 4 seconds.
- **Largest images (50 megapixels):** every job finishes in less than 15 seconds, plus up to 9 for each marked
  copy, and needs at most 1.7 GB of memory.
- **Hostile leaks:** about 15,500 random, distorted and damaged pictures. No crash, and nobody was blamed.
- **Failures:** killed workers, a stopped queue and a complete restart, all while jobs were running. Every job
  ended with a result or a clear error.
- **Tests:** 612, covering 99% of all lines.

### Known limits

- Photos of a screen were only simulated. Real ones also show the pixel grid of the monitor.
- A trace names a copy, not a person. Copies can be stolen.
- Pages with much empty space can carry marks only in the text, so small parts of them are hard to trace.
- Stored images are not encrypted beyond what the file storage does.
- Email addresses are not verified, and there was no way to delete an account (added in phase 5).

### Notes for the next phases

- **Phase 5:** the API listens only on its own machine. Caddy has to add HTTPS, and the API has to learn the real
  address of clients from it. Otherwise, all of them share one limit for logins.
- **Phase 5:** job IDs already appear in the logs of the API and the workers, which helps with JSON logs.
- **Phase 5:** many large uploads at the same time are kept in memory. The load test should try that.
- **Phase 5:** the workers' memory limit is for two at a time. More workers need more.

---

## Phase 5: Hardening, deployment and launch

**Exit check:** a stranger can open the live demo, trace a sample leak and understand the project from the README in
five minutes. **Passed.** The live demo is at <https://who-leaked.vercel.app>. A test plays the stranger, on a computer of
GitHub that has never seen the page: it opens it and traces a leak in less than 25 seconds, in three browsers. Reading the
README takes four minutes. Whether it is also *clear* is something that only a real person can tell.

The live demo runs without a server, see below. Moving the complete system to a server is finished as well, and was
rehearsed from beginning to end.

### What was built

| Part | What it does |
| --- | --- |
| `tests/fuzz/` | Feeds millions of broken files to everything that reads files |
| `.github/workflows/ci.yml` | Four security scanners, fuzzing, browser tests, and a rehearsal of releases and disasters on every push |
| `service/logs.py`, `service/api/metrics.py` | Logs as JSON with one number per request, and numbers for Prometheus |
| `deploy/monitoring/` | A dashboard and seven alerts, each with a test |
| `web/` | The page: leak a document yourself, damage it, and see whether it is traced. Plus hiding, reading and checking |
| `deploy/caddy/`, `deploy/compose.prod.yaml` | One door to the internet, with automatic HTTPS |
| `deploy/prepare_server.sh` | Turns a new Ubuntu server into the home of this project |
| `deploy/release.py` | Puts a new version live without interrupting anybody, and goes back if it does not work |
| `deploy/backup.py` | Encrypted backups at another company every night, and the way back |
| `benchmarks/load.py` | Fifty people who use the service at the same time |
| `standalone/` | The same page without a server: the engine runs in the visitor's browser. This is the live demo |
| `.github/workflows/demo.yml` | Visits the live demo every Monday and traces a leak |

### The ideas, in simple words

**Fuzzing.** A program invents broken files and watches which lines of our code they reach. Files that reach something
new are changed further. So it finds its way into corners that no human would think of.

**Releasing without a pause.** The new version starts *next to* the old one. When it is healthy, the web server sends new
visitors there. Only then does the old one stop, after finishing what it was doing. If the new one never gets healthy,
nobody notices anything, because the old one was never touched.

**One number per request.** Every request gets a random number that appears in its answer and in every line of the log
that it causes, in the API and in the worker. One search then tells the whole story.

**Alerts instead of staring.** Nobody looks at a dashboard all day. Prometheus checks simple rules every 15 seconds and
sends a message to a phone if one of them breaks for more than a moment.

**A demo without a server.** Browsers understand a second language next to JavaScript: WebAssembly. Other programs can be
translated into it, even Python itself, together with NumPy and OpenCV. So the page loads our engine once, and from then
on the visitor's own computer does the work. The web host only has to hand out files, and that costs nothing.

### Decisions, and why

- **Plain HTML, CSS and JavaScript.** The page has four screens. Without a framework there is nothing to build, no
  packages with holes, and a strict rule for the browser: only scripts from the page itself may run.
- **Guests.** Nobody creates an account to try a demo. A guest gets one without noticing, and it is deleted after a day.
- **The web server's image contains one program and no operating system.** The usual image had five known holes, all of
  them in programs that were not needed.
- **Settings are mounted as folders, not as single files.** Git replaces files instead of changing them, and a container
  would keep looking at the old one. A changed alert would never have arrived.
- **GitHub's key can do exactly one thing** on the server: start the release script with the name of a commit. The script
  checks that this commit is part of the main branch, because GitHub also hands out commits from strangers' copies.
- **Backups at another company.** A backup on the same server burns with it.
- **Every migration keeps the version before it working.** Otherwise, going back would be impossible.
- **The live demo runs in the browser.** There was no server for it, and eleven programs do not fit into anything that is
  free. A page made of files is always awake, cannot be overloaded, and never sees the pictures of its visitors.
- **Both versions share one page.** It only knows five functions: mark copies, trace a leak, hide, read, and check. One
  file asks the server for them, the other one does the work itself. So the same tests check both.
- **Vercel hosts it,** because it also sends our security headers. GitHub Pages cannot do that.

### What changed from the plan

1. **Semgrep, Trivy and all other tools are pinned by fingerprint.** In March 2026, attackers
   [got into Trivy itself](https://www.aquasec.com/blog/trivy-supply-chain-attack-what-you-need-to-know/) and moved its
   version tags to a malicious version. A fingerprint cannot be moved.
2. **The page is not made with React.** The plan allowed plain HTML, and it was enough.
3. **Backups contain the files, too, not only the database.** Without the original image, a campaign cannot trace
   anything.
4. **Added:** guests, deleting an account, alerts on a phone, and automatic tests for releases, rollback and restore.
5. **The live demo needs no server.** The plan was a small rented one with a domain name. That way is still open, but
   nothing depends on it anymore.

### Problems found, and how they were solved

| Problem | How it was found | Solution |
| --- | --- | --- |
| A JPEG that named a table which cannot exist crashed the program | Fuzzing, within seconds | A strict check of every number in the header, and the file is now a test |
| The first fuzzer tried 23 million files in 40 seconds and found nothing | Too fast to be true: it could not see our code, so it never got past the first byte | Load the code in the way that lets the fuzzer watch it, and always print how much of it was reached |
| Going back to an old version would have failed | Asking what happens if the new version has already changed the database | The old version accepts a newer database, and a test proves it |
| Two of 700 uploads failed during a release | Eight simulated visitors during three releases | A stopping API still accepts connections for a tenth of a second. Now the web server stops sending visitors there first: 13,001 requests, no failure |
| When the web server itself was replaced, the page was gone for four seconds | The same | It is replaced on its own now, which takes half a second, and only if its program has changed. New settings are loaded without a restart |
| 40 large uploads at the same time crashed the API. An account was not even needed | Trying it | Check who is asking before reading the file, let the others wait, and give memory back at once. 150 uploads now need half of the memory |
| One person could have used up the space of all guests for a whole day | My own load tests did exactly that | At most 40 guests per day from one address |
| Jobs of deleted campaigns vanished from the statistics | Comparing the numbers with what had really happened | Jobs stay, without their results |
| My own rule for the security scanner also complained about harmless code | Planting mistakes on purpose and counting | A narrower rule: three planted mistakes, three found, no false alarm |
| Every release left almost a gigabyte on the server for a week. Ten pushes a day would have filled a small disk | Working out how big the disk has to be | Only the last two versions stay, and the test of the releases counts them |
| Changing how passwords are hashed for the fuzzer broke nine other tests | Running everything together | The change only happens while fuzzing |
| Without a server, hiding a message failed | The same tests as for the version with a server | The library that turns passwords into keys needs threads, and the browser has none here. Another library gets the same result without them, and a test compares the two |
| Without a server, marking a photo from a phone took 27 seconds and 900 MB of memory | Trying one with 12 megapixels instead of a small sample | Nearly all of the time went into compressing PNG files. A lighter setting is more than three times faster and makes them 1 to 4% larger. Pictures above 4 megapixels are made smaller first. Now it takes 5 seconds |
| Tracing a leak needed 950 MB of memory in the browser, too much for some phones | Watching the memory of the sample | Half as many pixels are searched for features. That alone would have lost pages of text that are only a small part of a 4K screenshot (1 found instead of 10), so leaks that are larger than the original get a closer look. The whole benchmark was repeated: every kind of leak is found exactly as often as before |
| The first update of the live demo would have failed | Pressing "Redeploy" right after publishing | Vercel had stored the command of my very first attempt. Corrected, and tried again |

Not every guess was right. When the API ran out of memory, I first blamed waiting connections, then errors that hold on
to files. Both were wrong, and measurements showed it. In the end it was the C library, which keeps large blocks of
memory for later.

### Measured

- **Fuzzing:** about nine million broken files after the fix, no crash.
- **Releases:** four in a row with eight visitors, 13,001 requests, no failure, slowest answer 0.25 seconds. A release
  takes about 25 seconds. A broken version is recognised after a minute, and the old one keeps working.
- **Disaster:** all data deleted, service running again after 19 seconds, everything back 26 seconds later. A leak
  was still traced to the right person.
- **Fifty people at the same time:** 11,000 requests, no failure. 95% of all uploads were answered within 0.43 seconds and
  everything else within 0.38. Each worker finished 72 jobs per minute (hiding a message in a photo of three megapixels).
- **Large files:** 150 uploads of 25 MB at the same moment, all answered within 12 seconds.
- **Without a server:** the first visit loads 30 MB. Five marked copies of the sample take 2.3 seconds, the first leak is
  traced after 2.8, and every further one after 1.3. Three copies of a phone's photo take 5 seconds, and 20 copies 27.
- **Accessibility:** the automatic audit (axe) finds no problem on any screen, in light and dark.
- **Tests:** 693, of which 22 use the page in a real browser and 4 rehearse what happens on a server.

### Known limits

- The live demo has no accounts, no API and no dashboard. It turns JPEG files into PNG, makes large pictures smaller, and
  can only read and check PNG files.
- There is only one server. If it fails, the service is gone until the backup is restored.
- Deleted data stays in encrypted backups for up to eight days.
- The page is tested in Chrome, Firefox and the engine of Safari, but not on a real phone.
- The server was rehearsed on an Ubuntu system in a container, not on a rented one. A real certificate could not be tried.

---

## After the plan: a better page

The page worked, but it was plain, and it hid the most interesting thing: the mark itself. This was a complete redesign
with one idea: **an ultraviolet lamp.** By day, all copies look the same. Under the lamp, their real marks glow.

### What is new

| Part | What it does |
| --- | --- |
| `web/lamp.js` | A round window that follows the pointer and shows the page at night, a little enlarged |
| `web/darkroom.js` | Draws what glows: the difference between a copy and its original, or every pixel that a hidden message changed |
| `Trace.evidence` in the engine | Where in the original the mark was found, as a coarse grid. The API returns it as well |
| Real leaks | Save a copy, do to it whatever you like, and drop or paste the result. A screenshot is enough |
| Smaller things | Three usual ways of leaking with one click, black and white, undo, blacking out with a finger, samples for the detector |
| `standalone/offline.js`, `standalone/app/` | After the first visit, the page works without internet and can be installed like an app |

### Decisions, and why

- **Everything that glows is real.** It would have been easy to paint a pretty pattern. But this is a program about
  evidence, so the lamp shows the actual change of every pixel, and the result shows the actual map from the engine.
- **A place only glows if its evidence is clearly above chance.** Otherwise, blacked out parts would sparkle at random.
- **Yellow always means the same:** the marker that points at the leaker. By day it is the whole desk, and at night only
  what was marked shines in it.
- **Working without internet is the best proof of privacy.** Whoever does not believe that nothing is uploaded can
  switch it off and try.
- **The copies are made while the visitor still reads.** Handing them out used to take 2.3 seconds, now 0.4.

### Problems found, and how they were solved

| Problem | How it was found | Solution |
| --- | --- | --- |
| The browser painted the night again for every movement of the lamp, which would empty the battery of a phone | Recording a video of the page | Now it only moves two finished pictures against each other, which costs nearly nothing |
| The first answer took 9.4 seconds and the second only 2.9 | Measuring both | The page was still drawing glowing pictures for the first screen, which nobody saw anymore |
| Without animations, a change of a slider took more than six seconds | The tests, because they switch animations off | The browser waits until it has nothing else to do before it compresses a picture. Another way does it at once |
| "Start over" could not be clicked | A test that missed the button | When the mouse touched it, it became smaller and jumped away |
| The stamp of the last leaker stayed on the page | Looking at a screenshot that seemed to fail for another reason | It is taken away before anything is drawn |
| The sample for the detector gave a false alarm | Measuring it before offering it to visitors | It is a drawing, and the detector for JPEG files was trained on photos. As a PNG file, it gets 15%, and with a secret 99.9% |
| Older iPhones would have shown the page without colours | Reading which browsers know the function that picks them | Plain variables instead |

### Measured

- **The lamp** moves at 60 pictures per second, and the page never stands still for longer than 0.05 seconds.
- **A screenshot** of the page is enough, even if the page is only 340 pixels wide in it. The evidence is then still ten
  times stronger than necessary.
- **The three usual ways:** sent through a chat app, 34% of the mark is left, after scanning 55%, and after "Wreck it" 12%.
  All of them are enough.
- **Accessibility:** the automatic audit (axe) finds no problem on any of the seven screens, in light and dark.
- **Tests:** 712, of which 33 use the page in a real browser. The version without a server runs in Chrome, Firefox and
  the engine of Safari on every push.
