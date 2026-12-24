---
title: "Refactor Store: instance attributes + incremental read()"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-24
---

# Refactor `Store`: drop `@cache`, add incremental `read()`

## Goal
Replace the `@cache`-decorated `Store` methods (which re-fold records from disk
on every call) with a single in-memory model built once by an incremental
`read(lines)` pass.

## Proposal
Add `read(records: Iterable[dict])` that consumes already-parsed records. For
each record it:

1. updates `max_id` (track the highest numeric entity id seen),
2. appends the record to `self.records`,
3. then calls three updaters: `_apply_active`, `_apply_ident`, `_apply_schema`.

`load()` owns the JSONL decoding: it reads the file, `json.loads` each non-empty
line, and hands the parsed records to `read()`.

Drop the `@cache` decorators; keep all derived state on instance attributes
(`records`, `active`, `ident_map`, `schema_map`, `max_id`).

Historical (`--as-of`) queries are handled by a new `as_of(tx) -> Store` method:
it spins up a child instance (seeded from `self.records`, no disk re-read).
`__init__` accepts an optional `as_of` bound, and `read()` simply breaks out of
the loop once `rec["tx"] > as_of` (when `as_of` is not `None`).

## Implementation (`eavy/cli.py`)

```python
class Store:
    """In-memory view of the JSONL log (no @cache)."""

    def __init__(self, db_path: Path, as_of: int | None = None):
        self.db_path = db_path
        self._as_of = as_of                 # tx upper bound (None = latest)
        self.records: list[dict[str, Any]] = []              # parsed records
        self.active: dict[tuple[str, str, str], dict[str, Any]] = {}  # live triplets
        self.ident_map: dict[str, str] = {}                 # :db/ident -> eid
        self.schema_map: dict[str, dict[str, Any]] = {}     # eid -> schema defs
        self.max_id: int = 0
        self._loaded = False

    def read(self, records: Iterable[dict[str, Any]]) -> None:
        """Fold parsed records into the in-memory state (stop at `as_of`)."""
        for rec in records:
            if self._as_of is not None and rec["tx"] > self._as_of:
                break
            self._track_max_id(rec)
            self.records.append(rec)
            self._apply_active(rec)
            self._apply_ident(rec)
            self._apply_schema(rec)

    def _track_max_id(self, rec: dict) -> None:
        raw = str(rec.get("e", ""))
        if raw.isdigit():
            self.max_id = max(self.max_id, int(raw))

    def _apply_active(self, rec: dict[str, Any]) -> None:
        key = (
            str(rec["e"]),
            rec["a"],
            json.dumps(rec["v"], sort_keys=True, separators=(",", ":")),
        )
        if rec["op"] == "+":
            self.active[key] = {
                "tx": rec["tx"],
                "op": "+",
                "e": str(rec["e"]),
                "a": rec["a"],
                "v": rec["v"],
                "t": rec.get("t"),
            }
        elif rec["op"] == "-":
            self.active.pop(key, None)

    def _apply_ident(self, rec: dict) -> None:
        if rec["a"] == ATTR_IDENT and isinstance(rec["v"], str):
            ident, eid = rec["v"], str(rec["e"])
            if rec["op"] == "+":
                self.ident_map[ident] = eid
            elif rec["op"] == "-" and self.ident_map.get(ident) == eid:
                del self.ident_map[ident]

    def _apply_schema(self, rec: dict) -> None:
        if rec["a"] in SCHEMA_ATTRS:
            eid = str(rec["e"])
            if rec["op"] == "+":
                self.schema_map.setdefault(eid, {})[rec["a"]] = rec["v"]
            elif rec["op"] == "-":
                defs = self.schema_map.get(eid)
                if defs is not None and defs.get(rec["a"]) == rec["v"]:
                    del defs[rec["a"]]
                    if not defs:
                        del self.schema_map[eid]

    # ---- read API: now driven by instance state ----
    def load(self) -> None:
        """Read the JSONL store once and fold it into memory."""
        if self._loaded:
            return
        records: list[dict[str, Any]] = []
        if self.db_path.exists():
            with self.db_path.open("r", encoding="utf-8") as fh:
                for line_no, line in enumerate(fh, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        records.append(json.loads(stripped))
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"Invalid JSON in {self.db_path}:{line_no}"
                        ) from exc
        self.read(records)
        self._loaded = True

    @loaded
    def get_records(self) -> list[dict[str, Any]]:
        return self.records

    @loaded
    def as_of(self, tx: int) -> "Store":
        """New Store replaying this instance's records up to `tx` (no re-read)."""
        child = Store(self.db_path, as_of=tx)
        child._loaded = True
        child.read(self.records)
        return child

    # Historical (--as-of) views are obtained via store.as_of(tx)
    @loaded
    def get_active(self) -> list[dict[str, Any]]:
        return [self.active[k] for k in sorted(self.active)]

    @loaded
    def resolve(self, token: str) -> str:
        """Resolve a :db/ident alias to its canonical entity ID if present."""
        return self.ident_map.get(token, token)

    @loaded
    def get_schema(self, attr: str) -> dict[str, Any]:
        """Retrieve current schema definitions for a specific attribute."""
        eid = self.ident_map.get(attr)
        return dict(self.schema_map.get(eid, {})) if eid else {}

    @loaded
    def next_id(self, start: int = 1) -> str:
        """Allocate the next numeric entity ID across the transaction log."""
        return str(max(self.max_id, start - 1) + 1)

    @loaded
    def append_batch(
        self, ops: list[tuple[str, str, str, Any]]
    ) -> list[dict[str, Any]]:
        """Append multiple (+ / -) assertions under a single shared tx ID."""
        tx = (self.records[-1]["tx"] + 1) if self.records else 1
        t = datetime.now(timezone.utc).isoformat()
        entries = [
            {"tx": tx, "op": op, "e": entity, "a": attr, "v": value, "t": t}
            for op, entity, attr, value in ops
        ]
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.db_path.open("a", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
        self.read(entries)  # fold new entries into in-memory state
        return entries
```

## Design notes
- Read API methods (`get_records`, `as_of`, `get_active`, `resolve`,
  `get_schema`, `next_id`, `append_batch`) are wrapped in a `@loaded`
  decorator that calls `self.load()` first, instead of each method calling it
  explicitly. Functionally equivalent; keeps the bodies terse.
- `_apply_active` stores a normalized dict with exactly the keys
  `tx/op/e/a/v/t` (not `{**rec}`), so the shape of live triplets is stable
  regardless of any extra keys a record might carry.
- Retractions (`-` ops) are handled in `_apply_ident` / `_apply_schema`.
  `schema_map` is keyed by eid (not attr name) so retracting/re-asserting an
  ident needs no re-keying of schema entries; `get_schema` resolves via
  `ident_map`.
- `append_batch` writes target the live (unbounded) store; `load()` runs first
  via the `@loaded` decorator, then the new `entries` are folded into memory
  via `self.read(entries)` (this replaces the old cache clears).

## Verification
- `put` / `get` / `query` / `schema show` return the same results as before.
- `--as-of N` returns the same rows as folding records up to tx `N`
  (via `store.as_of(N)`).
- Two consecutive reads no longer re-parse the file (state is reused).
- `next_id` still allocates the next numeric id after existing records.
- A `put` immediately followed by `get` returns the value (write folded into
  memory by `append_batch` via `self.read(entries)`).
