---
title: "Emit JSONL log-compatible projections under --json in eavy/cli.py"
status: in-progress
author: bch
agent: maki
branch: main
updated: 2026-12-22
---

# Task: Emit JSONL log-compatible projections under `--json` in `eavy/cli.py`

## Intent
Change `eavy`'s `--json` output on read/query commands (`get`, `query`) from a pretty-printed JSON array to **JSONL** (one JSON object per line) containing the full transaction-log fields (`tx`, `op`, `e`, `a`, `v`). This lets users redirect output directly into a projection file (e.g. `eavy query ... --json > proj.jsonl`) and pass that file back into `-d / --db` as-is.

## Decisions & Constraints
- **Single JSON flag:** Keep only `--json`. Do **not** add `--pretty` or `--jsonl`.
- **No output-file flag:** Do **not** add `--out` / `-o`; rely on standard shell redirection (`>`).
- **Store-compatible schema:** Every emitted line must be valid JSON matching `store.jsonl` records (`tx`, `op`, `e`, `a`, `v`) so `load_log()` can read it without changes.
- **Projection filtering:** Optional `--attrs` may filter which attributes are included in the projected rows, while preserving `tx`, `op`, `e`, `a`, `v` on each emitted line.

## Code Changes

### 1. Track latest `tx` and `op` when folding active triplets
Update `active_triplets()` (or add a helper) so `get` and `query` retain the originating `tx` and `op` for each active `(e, a, v)` entry rather than discarding them.

```python
def active_records(
    records: list[dict[str, Any]],
    as_of: int | None = None,
) -> list[dict[str, Any]]:
    """Fold transaction records up to `as_of` into currently asserted log entries."""
    active: dict[tuple[str, str, str], dict[str, Any]] = {}
    for rec in records:
        if as_of is not None and rec["tx"] > as_of:
            break
        key = (
            str(rec["e"]),
            rec["a"],
            json.dumps(rec["v"], sort_keys=True, separators=(",", ":")),
        )
        if rec["op"] == "+":
            active[key] = {
                "tx": rec["tx"],
                "op": "+",
                "e": str(rec["e"]),
                "a": rec["a"],
                "v": rec["v"],
            }
        elif rec["op"] == "-":
            active.pop(key, None)
    return [active[k] for k in sorted(active)]

```

### 2. JSONL emitter helper

Add a single helper for `--json` output so `get` and `query` both stream one compact JSON record per line.

```python
def emit_jsonl(records: list[dict[str, Any]]) -> None:
    """Emit log-compatible JSONL records (one object per line)."""
    for rec in records:
        print(json.dumps(rec, separators=(",", ":")))

```

### 3. Update `cmd_get` and `cmd_query` (and optional `--attrs`)

Use `active_records()` and `emit_jsonl(rows)` when `args.json` is set.

```python
def project_records(
    records: list[dict[str, Any]],
    attrs: set[str] | None = None,
) -> list[dict[str, Any]]:
    if not attrs:
        return records
    return [rec for rec in records if rec["a"] in attrs]


def cmd_get(args: argparse.Namespace) -> int:
    records = load_log(args.db)
    entity = resolve_entity(records, args.entity)
    rows = [
        rec
        for rec in active_records(records, as_of=args.as_of)
        if rec["e"] == entity and (args.attr is None or rec["a"] == args.attr)
    ]
    rows = project_records(rows, set(args.attrs) if args.attrs else None)

    if args.json:
        emit_jsonl(rows)
        return 0
    if not rows:
        return 1
    for rec in rows:
        print(f"{rec['a']}\t{json.dumps(rec['v'])}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    e_pat = args.entity
    a_pat = args.attr
    v_pat = args.value
    v_parsed = None if v_pat in (None, "?") else parse_value(v_pat)

    records = load_log(args.db)
    if e_pat != "?":
        e_pat = resolve_entity(records, e_pat)

    rows: list[dict[str, Any]] = []
    for rec in active_records(records, as_of=args.as_of):
        if e_pat != "?" and rec["e"] != e_pat:
            continue
        if a_pat != "?" and rec["a"] != a_pat:
            continue
        if v_pat is not None and v_pat != "?" and rec["v"] != v_parsed:
            continue
        rows.append(rec)

    rows = project_records(rows, set(args.attrs) if args.attrs else None)

    if args.json:
        emit_jsonl(rows)
    else:
        for rec in rows:
            print(f"{rec['e']}\t{rec['a']}\t{json.dumps(rec['v'])}")
    return 0

```

### 4. Parser check

* Confirm `build_parser()` has **only** `--json` (no `--pretty`, no `--jsonl`, no `--out`).
* Optionally add `--attrs` (`nargs="+"`, `default=None`) to `p_get` and `p_query`.

## Verification

1. Run `eavy query ? :user/role '"admin"' --json > admins.jsonl`.
2. Confirm every non-empty line in `admins.jsonl` parses as JSON with keys `{"tx", "op", "e", "a", "v"}` and `op == "+"`.
3. Run `eavy -d admins.jsonl get 1 --json` and verify it succeeds and returns the projected rows.

