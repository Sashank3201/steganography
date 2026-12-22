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

## Where the bits go

A *slot* is one place that can hold a bit. In a PNG it is the last bit of one colour value, numbered
left to right, top to bottom, red then green then blue. Transparency is never used.

The salt, header and body each get their own random set of unused slots, filled in ascending order with
the most significant bit first. To choose `count` slots with a key:

1. Read AES-256-CTR keystream (zero initial counter) as little-endian 64-bit integers.
2. Skip values at or above the largest multiple of the slot count, so that no slot is favoured. Take
   the rest modulo the slot count.
3. Skip slots that are already used, and stop after `count` distinct ones.
4. If `count` is more than half of the free slots, draw the slots to leave out instead. Otherwise the
   last few draws would take very long.

## Why it is built this way

**The salt is stored apart, at public positions.** The keys decide where bits are hidden, but the keys
depend on the salt. If the salt were hidden at secret positions, nobody could find it, not even with the
right password. Its slots are chosen with an all-zero key, so anyone can read the salt. That is safe: a
salt is random and does not need to be secret.

**The magic bytes are at secret positions.** At a fixed position, "STEG" would tell every observer that
the image hides something. Only the right password leads to it. This is also why a wrong password and a
clean image give the same error: the program cannot tell them apart.

**The size is in the header.** Without it, extraction would not know where the message ends.

**Slots come from a cipher, not from NumPy's random generators.** Those are predictable, and NumPy may
change their output between versions, which would make old messages unreadable.

**The version can only be read after the keys are derived.** A future format with different Argon2id
settings will have to try the settings of each version in turn.
