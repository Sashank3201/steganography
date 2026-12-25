# Measurements

Every number and chart comes from a script in [`benchmarks/`](../benchmarks), so anybody can repeat it. The first run
downloads 500 photos from the Open Images dataset (CC BY 2.0, about 180 MB). It takes about 25 minutes, or eight with
`--photos 50`:

```console
$ uv run --group bench python -m benchmarks
```

## Who leaked it?

Everybody gets a copy with an invisible mark of their own. When one of them turns up where it should not, the
service finds out whose copy it was, even after editing.

![The original, a marked copy, the mark itself and a leak](charts/marks.png)

| What happened to the copy | Traced: 100 photos | Traced: 12 pages of text |
| --- | --- | --- |
| Saved as JPEG at quality 95 to 30 | 100% | 100% |
| Brightness or contrast changed by up to 20%, or noise added | 100% | 100% |
| Cropped by 10%, 30% or 50% | 100% | 100% |
| Shrunk to 75% or 50% | 100% | 100% |
| Shrunk to 25% | 99% | 58% |
| Screenshot, or a (simulated) photo of a screen | 100% | 100% |
| Rotated by 3 degrees | 100% | 100% |
| Denoised | 99% | 100% |
| Bent by up to 2 pixels | 100% | 92% |
| Cropped by 30%, shrunk to 50% and saved at quality 50 | 98% | 100% |

If up to 20 people blend their copies to blur the marks, all of them are named. Nobody was named wrongly in
3,920 tries. The risk of that is not an estimate but has a proven upper limit of one in a million:
[leak-tracing.md](leak-tracing.md) explains why.

## How long can a message get before it is noticed?

![Detection rate against message size for three hiding methods](charts/detection.svg)

A detector gets a clean and an altered photo and has to pick the altered one. In a small photo of 512x320
pixels, the simple JPEG method (plain mode) gives itself away with the shortest message: the detector is
right 72% of the time for 16 bytes and 94% for 128. The PNG method is found in 75% of cases at half a
kilobyte. **Secret mode stays at a coin toss up to 512 bytes.** It refuses messages longer than about 930
bytes in such a photo, where the detector is right 58% of the time.

The detectors behind this chart are trained for exactly one method and one message size, which is the worst
case for the sender. [THREAT_MODEL.md](../THREAT_MODEL.md) says what these numbers do not cover.

## How much does it change the picture?

![Image quality against message size for three hiding methods](charts/quality.svg)

The changes are hard to see. At its limit, secret mode reaches about 55 dB (SSIM 0.9995). Robust mode
changes more: 43.6 dB on average and 41.8 dB at worst for a 28-byte message.

## Does it survive being saved again?

![Messages read back and wrong bits against JPEG quality](charts/robustness.svg)

In robust mode, a 28-byte message came back from all 100 test photos after saving them again at quality 95
to 50, and from 99 of them at quality 40, where more than a tenth of the bits arrive wrong. About nine in
ten survive a 10% change in brightness or contrast. Resizing and cropping destroy the message.

## How many people can use the service at the same time?

[`benchmarks/load.py`](../benchmarks/load.py) lets people upload a photo of three megapixels, hide a message in it, wait
for the result and download it, over and over again, with pauses of one to five seconds.

With two workers, 50 people at the same time, and two minutes of that:

| Request | How many | Half of them within | 95% of them within | Failed |
| --- | --- | --- | --- | --- |
| Upload the photo (0.7 MB) | 327 | 60 ms | 430 ms | 0% |
| Start the job | 327 | 38 ms | 380 ms | 0% |
| Ask how it is going | 9,522 | 22 ms | 65 ms | 0% |
| Download the result | 283 | 29 ms | 76 ms | 0% |
| Delete a file | 566 | 24 ms | 62 ms | 0% |
| **Until the job is done** | 284 | **17 s** | **20 s** | 0% |

The API stays fast, because it only accepts the work. The workers are the limit: each of them hides a message in 72
photos per minute, so 50 busy people form a queue. Nothing is lost, it just takes longer. With 10 people instead of 50,
half of all jobs are done after 1.1 seconds, and 95% after 2.1.

Four workers instead of two finished 30% more jobs, not twice as many, because they had to share the same four processor
cores with everything else, the test included. More speed needs more cores.

Measured on a virtual machine with 4 cores (Intel Xeon, 2.1 GHz) and 16 GB of memory. Everything ran on that one machine.
During the test, the whole service used less than 2 GB.

## Can a new version be released without anybody noticing?

Eight visitors used the site without a pause while four versions were released one after the other. **All 13,001 requests
were answered**, the slowest within a quarter of a second (uploads included). The first attempts were worse, and
[progress.md](../progress.md) tells how the last failing requests were found.

A [test](../tests/server/test_server.py) repeats the releases on every push, together with a version that is broken on
purpose, and with a server that loses all of its data and gets it back from the backup.

## Can one person bring it down with large files?

150 uploads of 25 MB each, sent at the same moment, were all answered within 12 seconds. The API needed 535 MB of its
1 GB of memory, and other visitors waited 0.3 seconds at most. Before this was measured and fixed, 40 were enough to
crash it.
