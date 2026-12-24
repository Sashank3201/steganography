# Threat model

Who might work against someone using this program, what stops them, and what does not.

**Ground rule (Kerckhoffs's principle):** attackers know this program in every detail, including its source
code. The only secret is the password. Nothing here relies on the method being unknown.

## What is protected

| | Secret mode | Robust mode | Plain mode |
| --- | --- | --- | --- |
| The message cannot be read | Yes | Yes | Yes |
| Changes to the message are noticed | Yes | Yes | Yes |
| Nobody notices that there is a message | Up to a limit, see below | No | No |
| The message survives JPEG recompression | No | Yes | No |

PNG files only have a secret mode, and it is weaker than the one for JPEG files.

## Who the attackers are

| Attacker | What they have | What they want |
| --- | --- | --- |
| Observer | The finished image, this program, and detectors they can train on any number of photos | To find out whether there is a message, and what it says |
| Password guesser | The same, and a lot of computing power | To try passwords until one fits |
| Someone in the middle | The chance to change the image before it arrives | To destroy, change or replace the message |
| Sender of a hostile file | The chance to have someone open a specially crafted image | To crash the program, use up its memory, or run their own code |
| Someone who gets the device later | Files and traces left on disk | To learn what was hidden or read |

## Threats and defences

| Threat | Defence | How it was checked |
| --- | --- | --- |
| Reading the message | AES-256-GCM from an audited library. The salt gives every message its own key, and the nonce is random | A separate decoder, written only from the format description, gets the same results |
| Guessing the password | Argon2id makes every guess use 64 MiB of memory. A random salt means that guesses cannot be prepared in advance. Passwords need at least 12 characters | Key derivation is compared with a second Argon2id implementation |
| Changing or replacing the message | The GCM tag covers the message, the salt and the header | Flipping any single bit is noticed |
| Finding out that there is a message | Changes only where they stand out the least, positions that depend on the password, and a limit on the message size | Attacked with our own detectors, see below |
| Destroying the message | Robust mode: error correction and up to five copies. Every image is tested before it is handed out | Attack test bench with recompression, noise, brightness, contrast, resizing and cropping |
| Crashing the program or using up its memory | Limits on pixels and on JPEG scans before anything is decoded, and our own strict JPEG parser in front of the decoder | About 490,000 corrupted PNG and 170,000 corrupted JPEG files, no crash |
| Running code through a model file | The detectors are stored as plain numbers, not in Python's pickle format, which can contain code | Loading refuses pickled data |
| Finding traces afterwards | No password on the command line, no secrets in error reports, and temporary files are deleted | Tests for each |

## How well secret mode hides

The question for an observer is: how often do they pick the right one out of a clean and an altered photo?
50% is a coin toss. The numbers assume the worst case for the sender: a detector trained for exactly this
method and message size, on the same kind of photos.

![How long a message can get before it is noticed](docs/charts/detection.svg)

| Message in a photo of 512x320 pixels | PNG | JPEG, secret mode | JPEG, plain mode |
| --- | --- | --- | --- |
| 128 bytes | 60% | 51% | 94% |
| 256 bytes | 66% | 51% | 99% |
| 512 bytes | 75% | 52% | 100% |
| 1,024 bytes | 86% | 59% | 100% |
| 2,048 bytes | 94% | 75% | 100% |

Secret mode refuses to go further than 0.15 bits per nonzero coefficient. In a typical photo of this size
that is 927 bytes, where the detector is right 58% of the time. PNG files have no such limit, so there it is
up to the sender to keep messages short.

**What these numbers do not cover:**

- **Better detectors exist.** Deep neural networks trained on many thousands of photos see more than ours.
  Take the numbers as the least that an observer can do, not the most.
- **Larger photos at the same rate are easier to judge,** because they contain more evidence. The amount
  that can be hidden safely grows more slowly than the picture (the "square root law"). The numbers are
  for photos of 512x320 pixels.
- **Evidence adds up.** Someone who sees many photos from the same person can judge them together.

## What does not hold

These are known and accepted, so that nobody relies on them:

- **The original image gives everything away.** Whoever has it can compare the two. The same goes for two
  messages hidden in the same photo. Use a photo that exists nowhere else, and delete the original.
- **Robust mode is visible to anyone.** `steg analyze` recognises it with certainty, without the password.
- **A PNG photo is unusual in itself.** Cameras and phones save photos as JPEG.
- **A weak password is still weak.** Argon2id makes guessing slower, not impossible.
- **Everyone who knows the password can read and write.** A message does not prove who wrote it. If the
  password gets out, all earlier messages can be read, too.
- **The rest of the file is not touched.** Location, time and camera model stay in the image's metadata.
- **The device has to be trustworthy.** The program does not wipe its memory, and deleted files can often be
  recovered from a disk.

## What the detector can and cannot say

`steg analyze` reports how many clean photos look less suspicious. This is not the probability that an image
hides something. If one photo in 10,000 carries a message, a detector that is wrong about only 1% of the
clean ones still raises about 100 false alarms for every photo it finds. Its result is a reason to look
closer, never proof.

About one in twenty innocent photos should reach a suspicion of 95%. Measured on 500 photos that the detector
has never seen:

| Innocent photo | Suspicion of 95% or more |
| --- | --- |
| PNG | 5.2% |
| PNG that was a JPEG before | 5.0% |
| JPEG saved once | 5.2% |
| JPEG saved twice | 4.0% |
| JPEG exactly as it was on the web | 2.8% |

JPEG photos from the web that were saved around quality 75 are the weak spot, with 9%.

It was trained on photos. Drawings, screenshots and scanned pages can look suspicious without hiding
anything.

## Planned for the web service

These belong to phase 4, when the program becomes a service with accounts and stored files. None of this
exists yet.

| Threat | Planned defence |
| --- | --- |
| Reading someone else's files | An ownership check on every request, random IDs, tests for access control |
| Overloading the service | Rate limits per API key, job quotas, limits on upload size |
| Hostile uploads | The checks above, in separate worker processes with a memory limit |
| Stealing the database | API keys stored as hashes, campaign keys encrypted with a master key kept elsewhere |
| Removing the mark from a leaked image | Robust marks, and lining the leak up with the original before reading them |
| Combining two marked copies to blur the mark | Not solved in the first version |
