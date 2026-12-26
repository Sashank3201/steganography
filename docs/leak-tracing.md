# Leak tracing: how the marks work

Every recipient gets a copy of the picture with a faint pattern of their own. Whoever has the original can
subtract it from a leak. What is left is noise plus one of the patterns, and the question is only: which one?

## Making a copy

1. The picture is divided into blocks of 8x8 pixels, like in a JPEG file.
2. In every block, the mark changes the brightness of eight low frequencies: a little more, or a little less.
   A JPEG file is changed directly in its stored numbers, so nothing is recompressed. In a PNG file, the
   colours of each pixel change together.
3. A sequence of random signs decides between more and less. It has one sign for every frequency of every
   block, so about 90,000 for a photo of 1024x700 pixels.

The signs come from a cipher, so nobody can predict them without the campaign's key:

```
own key = HKDF-Expand-SHA256(campaign key, "steg/v1/mark" + mark ID (8 bytes))
signs   = bits of the AES-256-CTR keystream of the own key: 1 is +, 0 is -
```

| Frequency (row, column) | (0,1) | (1,0) | (0,2) | (1,1) | (2,0) | (1,2) | (2,1) | (3,0) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Weight | 11 | 12 | 10 | 12 | 14 | 14 | 13 | 14 |

**How strong is the mark?** `strength * (texture / 6) ^ 0.7 * weight`, rounded to what a JPEG file can store.
The texture is the standard deviation of the calmest quarter of the block. Below 0.5, nothing changes. The
strength is as high as possible while the average change stays at 46 dB, and never above 0.7.

Before a copy is handed out, it is saved as JPEG at quality 50 and traced. If that fails, the campaign fails.

## Tracing a leak

1. **Line it up.** Corners and blobs that appear in both pictures (SIFT features) show how the leak was
   cropped, resized, turned or tilted. The leak is laid over the original accordingly, and mirrored if
   nothing fits.
2. **Subtract the original.** Before that, each frequency is scaled to match, because the leak may have more
   contrast or less detail.
3. **Judge the evidence.** The difference counts more where the mark was strong and less where the leak is
   noisy, for example under a black bar.
4. **Ask every recipient.** Multiply the evidence by a recipient's signs and add everything up. For the
   leaker, thousands of small numbers all point in the same direction. For everybody else, they cancel out.
5. **Show where it was found.** The same numbers, added up for each part of the original, say how much of the leaker's
   mark is left there. A part only counts if its evidence is at least twice what chance typically gives, so whatever was
   cut off or blacked out stays at zero. The page uses this map to let the mark glow, and the API returns it as
   `evidence`.

## Why nobody is blamed by accident

For somebody who has nothing to do with the leak, the signs are coin tosses that are independent of the leaked
picture, whatever that picture shows. The sum is then like a walk where every step goes left or right at
random. How far such a walk gets has a proven limit (Hoeffding's inequality): if *t* is the distance compared
to a typical walk, the chance of reaching it is below `exp(-t^2 / 2)`.

The service multiplies this by the number of recipients and names somebody only if the result is at most one in
a million. With 20 recipients, that takes a distance of 5.8, and with 100 it takes 6.1. This holds for any
picture, without having to trust a statistical model of photos.

In practice, the scores of a million innocent recipients followed the bell curve closely: 2.3% were above 2,
0.13% above 3, and the highest was 4.6. The leaker's score is usually between 30 and 250.

The result never claims less than one in a trillion, although the formula often would. At some point, mixing up
two files becomes more likely than chance.

## Why it is done this way

| Decision | Alternative | Why |
| --- | --- | --- |
| Add a pattern and subtract the original | Quantize the values (QIM), as robust mode does | With the original at hand, more of the evidence survives. At the same image quality, the score was 73 instead of 41 after saving at quality 30, and 75 instead of 57 after shrinking to half the size |
| One long sequence of signs for each recipient | A number of 64 bits with error correction | Two random numbers of 64 bits agree in about half of their bits. An innocent recipient would share half of the leaker's mark and look suspicious. Long sequences have nothing in common |
| The calmest quarter of a block decides | The whole block | Around a roof in front of the sky, noise in the sky would be visible |
| A limit for the strength | Only a limit for the average | In a mostly empty picture, the few busy places would get all of the change and show it |
| Features of every size | Only the clearest features | On a page of text, those are single letters, which look alike. After cropping and shrinking, none of 12 test pages could be lined up. Now all of them can |
| Noise averaged over 3x3 blocks | Each block for itself | Eight numbers are too few to judge noise. This helps the most with weak leaks |

## Blended copies

If several people average their copies, each mark becomes weaker, but none disappears. For 100 photos, copies
from 2, 5, 10 and 20 people were blended and saved at quality 75. Everybody involved was named every time.

## What does not work

- **Very small leaks.** At a quarter of the size, one photo in a hundred and four pages of text in ten could not
  be traced. The text itself is hardly readable then.
- **Empty pictures.** A white page or a clear sky has no place for a mark. The campaign fails and says so.
- **Heavy distortion.** A picture that is bent by many pixels, or redrawn by an AI, may lose its mark.
- **Photos of a screen were only simulated.** Real ones also show the pixel grid of the monitor.
- **It names a copy, not a person.** Copies can be stolen, and the owner of the campaign has all of them.
