---
title: "eavy Schema & Enforcement Spec"
status: done
author: bch
agent: maki
branch: main
updated: 2026-12-22
---

# eavy Schema & Enforcement Spec (One-Pager)

## Goal
Store schema metadata as normal EAV transactions inside the existing JSONL log (`store.jsonl`) so schema definitions are versioned, queryable with `--as-of`, and enforced on writes (`put`, `new --attr`, `retract`).

## Schema Vocabulary (Simplified)
Use Datomic-style `:namespace/name` keywords with `eavy`-specific shorthand:

| Schema attribute | Allowed values | Default if omitted |
| :--- | :--- | :--- |
| `:schema/type` | `type/str`, `type/int`, `type/float`, `type/bool`, `type/ref` | None (no type check) |
| `:schema/cardinality` | `cardinality/one`, `cardinality/many` | `cardinality/many` |
| `:schema/doc` | Any JSON string | None |

### Example log entries
```json
{"tx":1,"op":"+","e":":user/name","a":":schema/type","v":"type/str"}
{"tx":1,"op":"+","e":":user/name","a":":schema/cardinality","v":"cardinality/one"}
{"tx":1,"op":"+","e":":user/role","a":":schema/cardinality","v":"cardinality/many"}
{"tx":1,"op":"+","e":":user/org","a":":schema/type","v":"type/ref"}


## CLI Additions

* `eavy schema set ATTR [--type TYPE] [--cardinality CARD] [--doc DOC]`
* Validates `ATTR` with existing `attr_type` (`:namespace/name`).
* Appends `+` assertions for provided schema attributes under a single `tx` (and retracts prior `:schema/type` / `:schema/cardinality` values if changing them in the same `tx`).


* `eavy schema show [NAMESPACE] [--as-of TX] [--json]`
* Folds active schema assertions up to `tx` (optional `--as-of`) and prints attribute definitions (optionally filtered to `:NAMESPACE/*`).



## Enforcement Rules (Write Path)

1. **Bootstrap safety:** Built-in schema attributes (`:schema/type`, `:schema/cardinality`, `:schema/doc`) and `:db/ident` / `:entity/kind` must remain assertable without circular schema lookups.
2. **Type checking (`:schema/type`):**
* `type/str`: `isinstance(v, str)`
* `type/int`: `isinstance(v, int) and not isinstance(v, bool)`
* `type/float`: `isinstance(v, (int, float)) and not isinstance(v, bool)`
* `type/bool`: `isinstance(v, bool)`
* `type/ref`: string entity ID, `:db/ident` alias, or `{"ref": "<id-or-ident>"}` (reject unknown/missing targets unless `--allow-dangling-ref` is passed).
* On mismatch: reject the transaction with a clear error to `stderr` and exit `2` (do not append).


3. **Cardinality-one (`cardinality/one`):**
* On `put` (and `new --attr`), if an active value already exists for `(entity, attr)`:
* If equal to the new value, no-op (or skip duplicate `+`).
* If different, emit `"-"` for the old value and `"+"` for the new value in the **same `tx**`.




4. **Historical integrity:** Do not retroactively rewrite or delete past `tx` entries when a schema changes; enforce new rules from the current `tx` forward.

## Implementation Sketch (`eavy/cli.py`)

```python
VALID_TYPES = {"type/str", "type/int", "type/float", "type/bool", "type/ref"}
VALID_CARDINALITIES = {"cardinality/one", "cardinality/many"}
SCHEMA_ATTRS = {":schema/type", ":schema/cardinality", ":schema/doc"}

def check_type(schema_type: str | None, value: Any) -> None:
    if schema_type is None:
        return
    checks = {
        "type/str": lambda v: isinstance(v, str),
        "type/int": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "type/float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "type/bool": lambda v: isinstance(v, bool),
        "type/ref": lambda v: isinstance(v, str) or (isinstance(v, dict) and set(v.keys()) == {"ref"}),
    }
    if not checks[schema_type](value):
        raise ValueError(f"value {value!r} does not match {schema_type}")

```

## Verification Checklist

* `eavy schema set :user/name --type type/str --cardinality cardinality/one` succeeds and writes `tx` entries.
* `eavy put 1 :user/name 123` fails with exit `2` and does not append to `store.jsonl`.
* `eavy put 1 :user/name "Ada"` followed by `eavy put 1 :user/name "Ada Lovelace"` shares one `tx` containing `- "Ada"` and `+ "Ada Lovelace"`.
* `eavy schema show user --as-of 1 --json` emits valid JSONL round-trippable via `-d`.
