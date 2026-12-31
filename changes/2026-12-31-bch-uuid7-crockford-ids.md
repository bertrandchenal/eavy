---
title: "Use UUIDv7 + Crockford Base32 for `tx` and `eid` (git-friendly store)"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-31
---

# Use UUIDv7 + Crockford Base32 for `tx` and `eid`

## Goal

Make the store file (`.eavy/store.jsonl`) easier to read and diff in git by
using UUIDv7 values for `tx` (transaction id) and `eid` (entity id), encoded as
Crockford Base32 strings, instead of small incrementing integers.

## Why

- UUIDv7 is time-ordered and sortable, so `tx`/`eid` stay monotonically ordered
  without a central counter to rewrite.
- Crockford Base32 is compact and unambiguous (charset `0-9a-z`, excluding
  `i,l,o,u`), and avoids JSON integer rewriting.
- Append-only writes no longer need to "know" the next integer id.

## Proposed encoding helpers

The canonical alphabet is **lowercase**; the decoder accepts both cases plus the
`O`/`I`/`L` aliases.

```python
import os
import time
import uuid

CROCKFORD_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
CROCKFORD_DECODE = {ch: i for i, ch in enumerate(CROCKFORD_ALPHABET)}
CROCKFORD_DECODE.update({ch.upper(): i for i, ch in enumerate(CROCKFORD_ALPHABET)})
CROCKFORD_DECODE.update({"O": 0, "o": 0, "I": 1, "i": 1, "L": 1, "l": 1})


def uuid7() -> uuid.UUID:
    """Generate an RFC 9562 UUIDv7 as a uuid.UUID (pre-3.14 stdlib fallback)."""
    ms = time.time_ns() // 1_000_000
    rand = bytearray(os.urandom(10))

    # 48-bit big-endian Unix epoch milliseconds + version 7 + variant 10
    rand[0] = 0x70 | (rand[0] & 0x0F)
    rand[2] = 0x80 | (rand[2] & 0x3F)

    return uuid.UUID(bytes=ms.to_bytes(6, "big") + bytes(rand))


def to_crockford32(value: int) -> str:
    """Encode a 128-bit integer as a 26-char lowercase Crockford Base32 string."""
    if value < 0 or value >= (1 << 128):
        raise ValueError(f"value must be a 128-bit non-negative int, got {value!r}")

    chars = ["0"] * 26
    for i in range(25, -1, -1):
        chars[i] = CROCKFORD_ALPHABET[value & 0x1F]
        value >>= 5
    return "".join(chars)


def from_crockford32(token: str) -> uuid.UUID:
    """Decode a Crockford Base32 UUID string back into a uuid.UUID."""
    cleaned = token.replace("-", "").strip()
    if len(cleaned) != 26:
        raise ValueError(f"expected 26-char Crockford Base32 string, got {token!r}")

    value = 0
    for ch in cleaned:
        digit = CROCKFORD_DECODE.get(ch)
        if digit is None:
            raise ValueError(f"invalid Crockford Base32 character {ch!r} in {token!r}")
        value = (value << 5) | digit

    if value >= (1 << 128):
        raise ValueError(f"Crockford Base32 value exceeds 128 bits: {token!r}")
    return uuid.UUID(int=value)
```

Note: Python 3.14 ships `uuid.uuid7()`; the fallback above keeps pre-3.14 support.

## Design decisions

### 1. Lowercase alphabet

Canonical Crockford encoding is lowercase (`0-9a-z`). The decoder is
case-insensitive and also maps `O→0`, `I→1`, `L→1`.

### 2. Reversed representation for `eid`, normal order for `tx`

Because `eid` values are monotonic, emit the Crockford string **reversed** so the
random part comes first (short prefixes become more distinct). `tx` keeps the
normal order (time first) so transaction ids stay monotonically ordered and
`--as-of` semantics are preserved.

Example (same UUIDv7):

- normal (`tx`):        `01mb4nwk6af42vz67zjb1rv3kd`
- reversed (`eid`):     `dk3vr1bjz76zv24fa6kwn4bm10`

Implementation: a `reverse` flag (or separate `to_crockford32_rev` /
`from_crockford32_rev`) that reverses the 26-char string after encoding and
before decoding.

### 3. CLI prefixes vs full values

- Default (human) output shows `eid` as a **6-character** UUID prefix (like git
  short hashes) and accepts such prefixes as input, resolving them to a unique
  full id (ambiguous prefixes are an error).
- `tx` is never shown in human output; it only appears in JSON output.
- `--json` output shows **full** values (full Crockford/UUID strings, including
  `tx`, not prefixes).

## Related changes to the rest of the code

- **Store records / allocation**: `tx` and `e` become UUID/Crockford values
  instead of ints; `Store.append_batch` allocates `uuid7()` instead of
  `records[-1]["tx"] + 1`; `Store.next_id()` becomes `uuid7()`.
- **Ordering / indexes**: `Store.index` and `entities_for` order by the encoded
  `eid` (respecting the reversed representation); `as_of` compares time-ordered
  `tx` values.
- **Entity resolution**: `Store.resolve()` accepts a full UUID, a unique UUID
  prefix, and a `:db/ident` alias.
- **Refs**: `:type/ref` values are stored and resolved as `eid` UUIDs
  (`Store.resolve_ref`).
- **CLI**: `emit_facts` prints a 6-char `eid` prefix and does not show `tx`;
  `emit_jsonl` prints full values (including `tx`); `--as-of`, `--start-id`,
  and the argument handling of `get`/`match`/`put`/`retract` are updated for
  UUID ids/prefixes.
- **Migration**: none — existing `.eavy/store.jsonl` files will be recreated
  from scratch (no dual-read); old integer stores are discarded.


## Implementation

Implemented in `eavy/cli.py`; `README.md` and the help topics were updated
to match.

- Added Crockford Base32 + UUIDv7 helpers (`uuid7`, `to_crockford32`,
  `from_crockford32`, `encode_tx`/`encode_eid`, `new_tx`/`new_eid`,
  `tx_boundary_from_iso`, `display_value`).
- `Store`: `tx`/`e` are Crockford strings (tx normal, e reversed);
  `append_batch` allocates `new_tx()`; `next_id` and `--start-id` removed;
  `resolve` accepts alias/UUID/full-eid/prefix; `entities_for`/`index`
  order by encoded eid; `as_of` compares time-ordered tx strings.
- CLI: human output shows 6-char eid prefixes (refs too) and no `tx`;
  `--json` shows full values (including `tx`); `--as-of` takes ISO 8601;
  `get` reads stdin, `match -l` prints prefixes.
- No migration: store files are recreated from scratch.

Verified: prefix/full/UUID/alias/stdin resolution, refs, cardinality,
`--as-of` ISO filtering, `match -l | get`, and JSON full output.
