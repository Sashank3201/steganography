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
| Leaker | One marked copy of a confidential picture, or several | To publish it without being found out |
| Another user of the service | An account of their own | To read or change what belongs to others |
| Thief of the server's data | The database, its backups, or the logs | To read passwords and messages, or to remove marks |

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

## Leak tracing

Here the roles are reversed: the mark protects the sender of a picture, and the recipient may be the attacker.
They know how marks work, but not the campaign's key.

| Threat | Defence | How it was checked |
| --- | --- | --- |
| Removing the mark by editing the picture | The mark sits in low frequencies all over the picture, and the leak is lined up with the original before reading it | 29 kinds of editing on 100 photos and 12 pages of text, see [the measurements](docs/benchmarks.md#who-leaked-it) |
| Blending several copies to blur the marks | Every mark is a long random sequence, so a blend still contains all of them | Copies of 2, 5, 10 and 20 people, all of them named for all 100 photos |
| Blaming somebody who is innocent | Nobody is named unless the risk is below one in a million, by a proven upper limit | 3,920 traces without a wrong name. The highest of a million innocent scores was 4.6, and 5.8 would be needed |
| Creating a mark that points to somebody else | Marks come from a cipher. Without the key, nobody can tell what another person's mark looks like | Follows from the cipher |

**What does not hold:**

- **A trace names a copy, not a person.** The copy may have been stolen from its recipient. The owner of the
  campaign has all copies, and so does whoever runs the service. It is a reason to ask questions, not proof.
- **Marks can be destroyed** by shrinking a picture far enough, bending it a lot, or drawing it again.
- **The original carries no mark.** Whoever gets hold of it can publish that instead, and nobody can be named.
- **Recipients should know.** Tell them that their copies are marked. That is fair, and it prevents leaks better
  than finding them.

## The web service

| Threat | Defence | How it was checked |
| --- | --- | --- |
| Reading or using what belongs to others | Every ID is looked up together with the account. IDs are random, and other people's look like unknown ones | A second account tries every endpoint that takes an ID, and compares the answers |
| Guessing a login | Argon2id, at least 12 characters, 10 attempts per minute from one address and 30 on one account. Unknown addresses get the same answer after the same time | Tests, and timing both: 163 and 165 ms |
| Using a stolen API key | Keys can be revoked and cannot create further keys. The audit log shows what happened | Tests |
| Stealing the database | It holds only hashes of passwords and API keys. Campaign keys are encrypted with a master key kept elsewhere. Passwords and messages are never in it | A test searches the entire database for each of them |
| Reading passwords in Redis or in logs | They are encrypted, exist only in memory, and are deleted when a worker reads them. Errors never repeat what was sent | Tests, and a search through the logs of a complete run |
| Hostile images | Type and size are checked first. Everything else happens in workers without internet, root rights or a writable disk, and with limited memory and time | Tried from inside a running worker. The largest images need 1.7 of the 4 GB, whatever the job |
| A small file that unfolds into a huge image | Limits on pixels before anything is decoded | A PNG of 50 megapixels first needed more than 15 GB to analyze. Now it needs 0.6 GB |
| Overloading the service | Limits on requests, unfinished jobs, file sizes and storage, for each account | Tests |
| Sending many large files at once | A file is only read after checking who sends it, and only as many at once as fit into the memory | 150 uploads of 25 MB at the same moment. Before this was fixed, 40 crashed the API |
| Getting around the limits with a faked address | Only the address that the web server itself sees counts | Tried with the three headers that are used for it |
| Smuggling a script into the page | Texts from users are never treated as markup, and the browser may only run scripts from the page itself | Tests in a real browser try both |
| Listening to the connection | HTTPS with certificates that renew themselves. Browsers remember to use it, and TLS older than 1.2 is refused | Tried from outside |
| Losing or repeating work when something fails | Jobs are saved before they are queued, and only one worker can start each | Killed workers, stopped Redis and restarted everything while jobs were running |

## The page without a server

The [live demo](https://who-leaked.vercel.app) does everything in the visitor's browser.

| Threat | Defence | How it was checked |
| --- | --- | --- |
| Somebody else sees the pictures, names, passwords or messages | They never leave the browser. It may only contact the page's own address, and only gets files from there | Tests in three browsers fail as soon as the page sends anything or contacts anybody else. Another one switches off the internet, and everything still works. You can do that, too |
| A library with a back door, or one that was exchanged on the way | All of them are checked against their fingerprints while the page is built. After that, they come from the page's own address | An altered file stops the build |
| Hostile pictures | The browser locks every page in, and the program has the same limits and checks as on the server. Whatever happens stays in the page of the visitor who chose the picture | Tests with damaged and huge files. The fuzzing above covers the same engine, but newer versions of its libraries |

**What does not hold:**

- **You have to trust whoever hosts the page.** They could exchange the program for one that sends your pictures away.
  For real secrets, build the page yourself or use the command line.
- **The browser remembers the last original and its key,** so that a leak can be traced later. Whoever uses the same
  browser can find them. Deleting the data of the page removes them.

## The server and the way to it

| Threat | Defence | How it was checked |
| --- | --- | --- |
| Breaking into the server | Only SSH, with keys instead of passwords, and the website can be reached. The dashboard and the metrics cannot | A port scan from outside |
| Stealing the key that GitHub uses to release | It can start one script and nothing else, and that only accepts commits of the main branch | Tried commands, a shell and a tunnel, and commits from elsewhere |
| A library or tool with a hole or a back door | Everything from others is pinned by its fingerprint. Bandit, Semgrep, pip-audit and Trivy look for known problems on every push, and Dependabot suggests updates | Planted three mistakes, and all were found |
| Losing the server, or somebody deleting everything | Backups every night at another company, encrypted before they leave the server, kept for a week | Deleted everything, brought it back, and traced a leak |
| A new version that does not work | It starts next to the old one and only gets visitors when it is healthy | Released a broken version while people used the site |

**What does not hold:**

- **You have to trust whoever runs the server.** Passwords and images pass through it. For messages that nobody
  else may see, use the command line on your own computer.
- **Stored images are not encrypted** beyond what the file storage does by itself.
- **A login token cannot be revoked.** It expires after 30 minutes. Only deleting the account makes it useless at once.
- **Email addresses are not verified,** so anybody can register with any address.
- **Backups remember for longer.** What was deleted can still be in a backup for up to eight days.
- **There is only one server.** If it fails, the service is gone until somebody restores the backup.
- **Many attackers together can still be a nuisance.** With enough addresses, they can use up the space for guests. The
  service survives, but new guests have to wait.
