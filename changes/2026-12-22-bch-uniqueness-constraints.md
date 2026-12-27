---
title: "eavy Uniqueness Constraints Spec"
status: todo
author: bch
agent: maki
branch: main
updated: 2026-12-22
---

# eavy Uniqueness Constraints Spec (One-Pager)

## Goal
Extend `eavy`'s EAV-stored schema and write path (`put`, `new --attr`,
and entity resolution) in `eavy/cli.py` to support **uniqueness
constraints** using `:schema/unique` with both `:unique/value` and
`:unique/identity`, while keeping the append-only JSONL log as the
source of truth.

## Schema Vocabulary
Add `:schema/unique` alongside the existing `:schema/*` attributes:

| Schema attribute | Allowed values                      | Default if omitted         |
|:-----------------|:------------------------------------|:---------------------------|
| `:schema/unique` | `:unique/value`, `:unique/identity` | None (no uniqueness check) |

### Example log entries
```json
{"tx":1,"op":"+","e":":user/email","a":":schema/type","v":"type/str"}
{"tx":1,"op":"+","e":":user/email","a":":schema/cardinality","v":"cardinality/one"}
{"tx":1,"op":"+","e":":user/email","a":":schema/unique","v":":unique/identity"}
{"tx":1,"op":"+","e":":invite/code","a":":schema/unique","v":":unique/value"}

```

## CLI & Resolution Behavior

1. **`schema set`:** Accept `--unique
   {none,:unique/value,:unique/identity}` (validate with `attr_type`
   if using keyword validation; retract any prior `:schema/unique`
   assertion in the same `tx` when changing or clearing it).
2. **`schema show`:** Include `:schema/unique` in folded attribute
   definitions.
3. **Lookup-ref / alias resolution (`resolve_entity`):**
* Continue resolving `:db/ident` aliases.
* Allow lookup resolution on attributes marked `:unique/identity`
  (e.g., `user:ada@example.com` or an explicit lookup helper), and
  **do not** allow upsert/identity resolution on `:unique/value`.



## Enforcement Rules (Write Path)

Always evaluate uniqueness against **active (folded) head state**, not
raw historical `+` lines or `--as-of` snapshots:

1. **Same-entity re-assertion:** If `(other_e, attr, v_key)` only
   exists for `other_e == entity`, it is **not** a conflict (let
   `cardinality/one` replace the value in the same `tx`).
2. **Conflict on another entity (`other_e != entity`):**
* **`:unique/value`:** Always reject with a clear error on `stderr`
  and exit `2` (do not append).
* **`:unique/identity`:** Reject on explicit `put` / `new --attr`
  conflicts by default (exit `2`, do not append) to prevent accidental
  overwrites; only merge/upsert if an explicit upsert/identity path is
  invoked (e.g., `--upsert` or lookup-ref targeting).


3. **Retractions & replays:** Retracted values free the constraint for
   reuse. When reading a JSONL projection via `-d` for reads, do not
   fail on historical entries; validate new writes against the loaded
   active state.

## Implementation Sketch (`eavy/cli.py`)

```python
VALID_UNIQUES = {":unique/value", ":unique/identity"}
SCHEMA_ATTRS = {":schema/type", ":schema/cardinality", ":schema/unique", ":schema/doc"}


def canonical_value_key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def check_uniqueness(
    active_records: list[dict[str, Any]],
    schema_unique: dict[str, str],
    entity: str,
    attr: str,
    value: Any,
    *,
    allow_upsert: bool = False,
) -> str | None:
    mode = schema_unique.get(attr)
    if mode not in VALID_UNIQUES:
        return None

    target_key = canonical_value_key(value)
    conflicts = [
        rec["e"]
        for rec in active_records
        if rec["a"] == attr
        and rec["e"] != entity
        and canonical_value_key(rec["v"]) == target_key
    ]
    if not conflicts:
        return None

    owner = conflicts[0]
    if mode == ":unique/identity" and allow_upsert:
        return owner
    raise ValueError(
        f"uniqueness conflict ({mode}) on {attr}: value {value!r} already belongs to entity {owner}"
    )

```

## CLI Usage Examples

Illustrative commands for the proposed behavior (entity ids are examples):

```bash
# Declare uniqueness modes on the schema
eavy schema set :user/email --unique :unique/identity
eavy schema set :invite/code --unique :unique/value

# Entity 1 owns the email
eavy new user --ident user:ada --attr :user/email ada@example.com
# -> tx=1 id=1 kind=user (user:ada)

# :unique/identity enables lookup/upsert resolution by value
eavy put user:ada@example.com :user/name "Ada"
# resolves to entity 1 (owner of :user/email = "ada@example.com")

# A second entity cannot claim the same email (exit 2, nothing appended)
eavy new user --ident user:bob --attr :user/email ada@example.com
# error: uniqueness conflict (:unique/identity) on :user/email:
#   value 'ada@example.com' already belongs to entity 1

# :unique/value always rejects a duplicate on another entity, even with --upsert
eavy new invite --ident invite:a --attr :invite/code welcome123
eavy put 3 :invite/code welcome123 --upsert
# error: uniqueness conflict (:unique/value) on :invite/code: ... (upsert not allowed)

# Retracting the value frees it for reuse
eavy retract 1 :user/email ada@example.com
eavy new user --ident user:bob --attr :user/email ada@example.com
# -> ok
```

## Verification Checklist

* `eavy schema set :user/email --type type/str --cardinality
  cardinality/one --unique :unique/identity` succeeds.
* Assigning the same email to entity `2` fails with exit `2` and
  leaves `store.jsonl` unchanged.
* Retracting the email from entity `1` allows entity `2` to assert it
  in a later `tx`.
* Assigning a duplicate `:unique/value` attribute always fails with
  exit `2` even if `--upsert` is passed.

