# Payload format, version 1

```
salt (16) | magic "STEG" (4) | version (1) | nonce (12) | body size (4) | ciphertext | GCM tag (16)
          |-------------------- header (21) ---------------------------- |--------- body ---------|
```

Sizes are in bytes and integers are big-endian. The body size counts the ciphertext and the tag.
Everything except the message adds up to 53 bytes.

## Keys

```
master       = Argon2id(password as NFC UTF-8, salt, 3 iterations, 64 MiB, 4 lanes, 32 bytes)
encryption   = HKDF-Expand-SHA256(master, "steg/v1/encryption")
header slots = HKDF-Expand-SHA256(master, "steg/v1/header-slots")
body slots   = HKDF-Expand-SHA256(master, "steg/v1/body-slots")
```

The message is encrypted with AES-256-GCM. The salt and header are authenticated along with it, so no
part of the payload can change unnoticed.

## Slots: where a bit can go

A *slot* is one place that can hold a bit. What it is depends on the image and the mode.

| Image and mode | A slot is | Order |
| --- | --- | --- |
| PNG, secret | The last bit of one colour value. Transparency is never used. | Left to right, top to bottom, red then green then blue |
| JPEG, secret | The last bit of one quantized DCT coefficient. Coefficients of 0, 1 and below -1022 are skipped, and so is the first one of each block. | Luma, then Cb, then Cr; blocks left to right, top to bottom; row by row inside a block |
| JPEG, robust | One of six luma frequencies in a complete 8x8 block. | Blocks left to right, top to bottom; frequencies as listed below |

The salt, header and body each get their own random set of unused slots, filled in ascending order with
the most significant bit first. The salt uses an all-zero key. To choose `count` slots with a key:

1. Read AES-256-CTR keystream (zero initial counter) as little-endian 64-bit integers.
2. Skip values at or above the largest multiple of the slot count, so that no slot is favoured. Take
   the rest modulo the slot count.
3. Skip slots that are already used, and stop after `count` distinct ones.
4. If `count` is more than half of the free slots, draw the slots to leave out instead. Otherwise the
   last few draws would take very long.

## Robust mode

**Storing a bit.** Multiply the coefficient by its quantization step to get its real value. An even
multiple of the spacing means 0, an odd multiple means 1.

| Frequency (row, column) | 2,0 | 1,1 | 0,2 | 1,2 | 2,1 | 3,0 |
| --- | --- | --- | --- | --- | --- | --- |
| Spacing | 14 | 12 | 10 | 14 | 13 | 14 |

**Reading a bit.** A value of `x` spacings reads as `(1 - cos(pi * x)) / 2`: 0 at even multiples, 1 at
odd ones, and close to 0.5 when it could be either.

**Error correction.** Salt, header and body are protected separately:

1. Split the bytes over `n = ceil(size / 223)` codewords: codeword `i` gets every `n`-th byte, starting
   at `i`.
2. Give each codeword 32 parity bytes. The code is Reed-Solomon over GF(256) with the field polynomial
   0x11D, generator 2 and first root 2^0, which is what the `reedsolo` library uses by default.
3. Store the data bytes in their original order, followed by the first parity byte of every codeword,
   the second of every codeword, and so on.
4. Repeat the result as often as it fits in the free slots, at most 5 times. The body needs room for at
   least 3 copies.

The receiver averages the copies of each bit and takes anything above 0.5 as a 1.

**Finding out the mode.** The receiver tries robust mode first. If the salt's error correction fails,
there is no robust message, and it tries secret mode.

## Why it is built this way

**The salt is stored apart, at public positions.** The keys decide where bits are hidden, but the keys
depend on the salt. If the salt were hidden at secret positions, nobody could find it, not even with the
right password. A salt is random and does not need to be secret.

**The magic bytes are at secret positions.** At a fixed position, "STEG" would tell every observer that
the image hides something. Only the right password leads to it. This is also why a wrong password and a
clean image give the same error: the program cannot tell them apart.

**Robust mode does not hide that it was used.** Its salt has error correction, so anyone can check
whether that error correction works out. It trades secrecy of the fact for robustness; the content stays
encrypted either way.

**The size is in the header.** Without it, extraction would not know where the message ends.

**Slots come from a cipher, not from NumPy's random generators.** Those are predictable, and NumPy may
change their output between versions, which would make old messages unreadable.

**Secret mode skips the coefficients 0 and 1.** Zeros are what makes a JPEG small. A 1 would turn into a
0, and the receiver would then skip it and lose its place. All other values only change into each other.

**Robust mode uses the quality-50 steps as spacing.** Recompression moves a value by at most half of its
new step. As long as that step is smaller than the spacing, the value stays closest to its own multiple.

**Robust mode uses middle frequencies.** Changes in the lowest ones are easier to see, and the highest
ones are the first to be thrown away.

**The version can only be read after the keys are derived.** A future format with different Argon2id
settings will have to try the settings of each version in turn.
