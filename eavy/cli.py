#!/usr/bin/env python3
"""eavy: store and query Datomic-style EAV (entity, attribute, value) triplets."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import uuid
from collections.abc import Iterable
from datetime import date, datetime, timezone
from bisect import bisect_left, bisect_right, insort
from functools import wraps, partial
from itertools import chain
from math import inf
from pathlib import Path
from typing import Any

Record = dict[str, Any]

DEFAULT_DB = Path(os.environ.get("EAVY_DB", "./.eavy/store.jsonl")).expanduser()
VERSION = "0.1.0"

# Datomic-style attribute keywords
ATTR_IDENT = ":db/ident"
SCHEMA_TYPE = ":db/type"
SCHEMA_CARDINALITY = ":db/cardinality"
SCHEMA_DOC = ":db/doc"
SCHEMA_ATTR = ":db/attr"
ATTR_RE = re.compile(r"^:[a-z0-9._-]+/[a-z0-9._-]+$")
ALL_SCHEMA_ATTRS = {SCHEMA_TYPE, SCHEMA_CARDINALITY, SCHEMA_DOC, SCHEMA_ATTR}
BUILTIN_NAMESPACES = (":db/",)


def parse_value(raw: str) -> Any:
    """Parse JSON literals when possible; fall back to the raw string."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def is_builtin_attr(attr: str) -> bool:
    """Built-in attributes (:db/*) are writable without a schema."""
    return attr.startswith(BUILTIN_NAMESPACES)


def is_timestamp(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


def is_date(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def is_uuid(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        uuid.UUID(v)
        return True
    except ValueError:
        return False


def is_uri(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        return bool(urllib.parse.urlparse(v).scheme)
    except ValueError:
        return False


def check_type(schema_type: str | None, value: Any) -> None:
    """Enforce value matches the specified schema type."""
    if schema_type is None:
        return
    checks = {
        ":type/str": lambda v: isinstance(v, str),
        ":type/int": lambda v: isinstance(v, int) and not isinstance(v, bool),
        ":type/float": lambda v: isinstance(v, (int, float))
        and not isinstance(v, bool),
        ":type/bool": lambda v: isinstance(v, bool),
        ":type/ref": lambda v: isinstance(v, int) and not isinstance(v, bool),
        ":type/timestamp": is_timestamp,
        ":type/date": is_date,
        ":type/uuid": is_uuid,
        ":type/uri": is_uri,
    }
    if schema_type not in checks:
        return  # Ignore unknown types
    if not checks[schema_type](value):
        raise ValueError(f"value {value!r} does not match {schema_type}")


def attr_type(raw: str) -> str:
    """Validate and return a namespaced keyword attribute in :namespace/name form."""
    if not ATTR_RE.fullmatch(raw):
        raise argparse.ArgumentTypeError(
            f"invalid attribute '{raw}': expected :namespace/name (e.g., :user/name)"
        )
    return raw


def loaded(method):
    """Decorator: ensure the Store is loaded before calling the method."""

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        self.load()
        return method(self, *args, **kwargs)

    return wrapper


serialize = partial(json.dumps, sort_keys=True, separators=(",", ":"))


def same_val(rec_a, rec_b):
    return serialize(rec_a["v"]) == serialize(rec_b["v"])


class Store:
    """In-memory view of the JSONL log (no @cache)."""

    def __init__(self, db_path: Path, as_of: int | None = None):
        self.db_path = db_path
        self._as_of = as_of  # tx upper bound (None = latest)
        self.records: list[Record] = []  # parsed records
        self.active: dict[tuple[int, str], list[Record]] = {}  # live triplets
        self.ident_map: dict[str, int] = {}  # :db/ident -> eid
        self.max_id: int = 0
        self.index: list[tuple[str, int]] = []  # sorted (attr, ent) pairs
        self._loaded = False

    def read(self, records: Iterable[Record]) -> None:
        """Fold parsed records into the in-memory state (stop at `as_of`).

        `active`, `index` and `ident_map` are maintained incrementally by
        `_apply_active`.
        """
        for rec in records:
            if self._as_of is not None and rec["tx"] > self._as_of:
                break
            self._track_max_id(rec)
            self.records.append(rec)
            self._apply_active(rec)

    def _track_max_id(self, rec: Record) -> None:
        self.max_id = max(self.max_id, rec["e"])

    def _apply_active(self, rec: Record) -> None:
        key = (rec["e"], rec["a"])
        attr, eid, value = rec["a"], rec["e"], rec["v"]
        if rec["op"] == "+":
            existing = self.active.get(key)
            if existing is not None and any(same_val(rec, el) for el in existing):
                return  # duplicate value — skip
            if existing is None:
                self.active[key] = [rec]
                insort(self.index, (attr, eid))
            else:
                existing.append(rec)
            if attr == ATTR_IDENT:
                self._apply_ident(rec)
        elif rec["op"] == "-":
            current = self.active.get(key, [])
            edited = [el for el in current if not same_val(rec, el)]
            if len(edited) != len(current):
                # a matching value was actually removed
                if edited:
                    self.active[key] = edited
                else:
                    self.active.pop(key, None)
                    idx = bisect_left(self.index, (attr, eid))
                    if idx < len(self.index) and self.index[idx] == (attr, eid):
                        self.index.pop(idx)
                if attr == ATTR_IDENT and isinstance(value, str):
                    if self.ident_map.get(value) == eid:
                        del self.ident_map[value]

    def _apply_ident(self, rec: Record) -> None:
        if isinstance(rec["v"], str):
            self.ident_map[rec["v"]] = rec["e"]

    def load(self) -> None:
        """Read the JSONL store once and fold it into memory."""
        if self._loaded:
            return
        records: list[Record] = []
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
    def as_of(self, tx: int) -> "Store":
        """New Store replaying this instance's records up to `tx` (no re-read)."""
        child = Store(self.db_path, as_of=tx)
        child._loaded = True
        child.read(self.records)
        return child

    @loaded
    def get_active(self) -> Iterable[Record]:
        return chain.from_iterable(self.active.values())

    @loaded
    def entities_for(self, attr: str) -> list[int]:
        """Entity IDs having `attr`, in ascending numeric order."""
        lo = bisect_left(self.index, (attr, -1))
        hi = bisect_right(self.index, (attr, inf))
        return [eid for _, eid in self.index[lo:hi]]

    @loaded
    def resolve(self, token: str) -> int:
        """Resolve an entity token to its numeric entity ID.

        A :db/ident alias resolves to its canonical entity ID, a decimal
        string resolves to itself, anything else is rejected.
        """

        eid = self.ident_map.get(token)
        if eid is not None:
            return eid
        if token.isdigit():
            return int(token)
        raise ValueError(f"unknown entity {token!r}")

    @loaded
    def resolve_ref(self, attr: str, value: Any) -> Any:
        """Resolve a :type/ref value to an entity ID (int); pass through otherwise."""
        schema = self.get_schema(attr)
        if schema.get(SCHEMA_TYPE) != ":type/ref":
            return value
        if isinstance(value, str):
            return self.resolve(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ValueError(f"invalid ref value {value!r} for {attr!r}")

    @loaded
    def schema_eid(self, attr: str) -> int | None:
        """Entity ID defining `attr`, or None if `attr` has no schema."""
        for eid in self.entities_for(SCHEMA_ATTR):
            for rec in self.active.get((eid, SCHEMA_ATTR), ()):
                if rec["v"] == attr:
                    return eid
        return None

    @loaded
    def schema_defs(self, eid: int) -> Record:
        """Schema definitions (`a` -> `v`) for schema entity `eid`."""
        defs: Record = {}
        for a in ALL_SCHEMA_ATTRS:
            for rec in self.active.get((eid, a), ()):
                defs[a] = rec["v"]
        return defs

    @loaded
    def get_schema(self, attr: str) -> Record:
        """Retrieve current schema definitions for a specific attribute."""
        eid = self.schema_eid(attr)
        return self.schema_defs(eid) if eid is not None else {}

    @loaded
    def next_id(self, start: int = 1) -> int:
        """Allocate the next numeric entity ID across the transaction log."""
        return max(self.max_id, start - 1) + 1

    @loaded
    def append_batch(
        self, ops: list[tuple[str, int, str, Any]]
    ) -> list[Record]:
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

    def validate_triplet(
        self, entity: int, attr: str, value: Any, ignore_cardinality: bool = False
    ) -> list[tuple[str, int, str, Any]]:
        """
        Enforce schema type and cardinality constraints.
        Returns a list of required retractions.
        """
        schema = self.get_schema(attr)
        if not schema and not is_builtin_attr(attr):
            raise ValueError(
                f"attribute {attr!r} has no schema; define it first with "
                ":db/attr and :db/type facts"
            )

        # 1. Type Checking
        check_type(schema.get(SCHEMA_TYPE), value)

        # 2. Cardinality Checking
        retractions = []
        if (
            not ignore_cardinality
            and schema.get(SCHEMA_CARDINALITY) == ":cardinality/one"
        ):
            current_rec = self.active.get((entity, attr))
            current_val = current_rec and current_rec[0]["v"]
            if current_val is not None and serialize(current_val) != serialize(value):
                retractions.append(("-", entity, attr, current_val))

        return retractions


def emit_jsonl(records: list[Record]) -> None:
    """Emit log-compatible JSONL records (one JSON object per line)."""
    for rec in records:
        print(json.dumps(rec, separators=(",", ":")))


def fact_group_order(item):
    (ns, eid), _ = item
    return (ns, eid)


def emit_facts(rows: list[Record], compact=False) -> None:
    """Print facts grouped by (namespace, entity): '<eid>:<ns>/  key=value ...'.

    The namespace and key come from each row's attribute (':person/age' ->
    ns='person', key='age'); the leading ':' is dropped. Entities have no kind
    of their own, so a multi-namespace entity is split into one line per
    namespace.
    """
    groups: dict[tuple[str, str], list[tuple[str, Any]]] = {}
    for rec in rows:
        a = rec["a"]
        if a.startswith(":") and "/" in a:
            ns, name = a.split("/", 1)
            ns = ns.lstrip(":")
        else:
            ns, name = "", a
        groups.setdefault((ns, rec["e"]), []).append((name, rec["v"]))

    sep = "  " if compact else "\n  "
    for (ns, eid), items in sorted(groups.items(), key=fact_group_order):
        ref = f"{eid}:{ns}/" if ns else str(eid)
        pairs = sep.join(
            f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in sorted(items, key=lambda kv: kv[0])
        )
        print(f"{ref}{sep}{pairs}")


def cmd_put(store: Store, args: argparse.Namespace) -> int:
    value = parse_value(args.value)
    attr = args.attr

    try:
        entity = store.resolve(args.entity)
        value = store.resolve_ref(attr, value)
        retractions = store.validate_triplet(entity, attr, value)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # No-op: the exact value is already active for this (entity, attr)
    current = store.active.get((entity, attr), [])
    if any(serialize(value) == serialize(rec["v"]) for rec in current):
        tx = store.records[-1]["tx"] if store.records else 0
        if not args.json:
            print(f"tx={tx} (no-op: value already present)")
        return 0

    ops = retractions + [("+", entity, attr, value)]

    # Batch all operations (retracts + assertion)
    entries = store.append_batch(ops)
    entry = entries[-1]

    if args.json:
        emit_jsonl([entry])
    else:
        print(f"tx={entry['tx']} + {entry['e']} {entry['a']} {json.dumps(entry['v'])}")
    return 0


def cmd_get(store: Store, args: argparse.Namespace) -> int:
    if args.as_of is not None:
        store = store.as_of(args.as_of)
    eids = {store.resolve(tok) for tok in args.args}
    rows = [rec for rec in store.get_active() if rec["e"] in eids]

    if args.json:
        emit_jsonl(rows)
        return 0
    if not rows:
        return 1
    emit_facts(rows, args.compact)
    return 0


def cmd_retract(store: Store, args: argparse.Namespace) -> int:
    try:
        entity = store.resolve(args.entity)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    attr = args.attr
    value = args.value

    if attr is not None and value is not None:
        # Retract a specific fact: (entity, attr, value)
        parsed = store.resolve_ref(attr, parse_value(value))
        matches = store.active.get((entity, attr))
        if not matches:
            print(
                f"error: no active fact for entity={entity} attr={attr}",
                file=sys.stderr,
            )
            return 2
        if not any(serialize(parsed) == serialize(m["v"]) for m in matches):
            print(
                f"error: no active fact for value={value} where entity={entity} attr={attr}",
                file=sys.stderr,
            )
            return 2
        ops = [("-", entity, attr, parsed)]

    else:
        # Retract all active facts matching (entity[, attr])
        ops = [
            ("-", rec["e"], rec["a"], rec["v"])
            for rec in store.get_active()
            if rec["e"] == entity and (attr is None or rec["a"] == attr)
        ]
        if not ops:
            scope = f" entity={entity}" + (f" attr={attr}" if attr else "")
            print(f"error: no active facts to retract for{scope}", file=sys.stderr)
            return 2

    entries = store.append_batch(ops)

    if args.json:
        emit_jsonl(entries)
    else:
        for entry in entries:
            print(
                f"tx={entry['tx']} - {entry['e']} {entry['a']} {json.dumps(entry['v'])}"
            )
    return 0


def cmd_find(store: Store, args: argparse.Namespace) -> int:
    if args.as_of is not None:
        store = store.as_of(args.as_of)
    attr = args.attr
    eids = None
    if args.entity is not None:
        eids = {store.resolve(tok) for tok in args.entity.split(",")}
    value = None
    if args.value is not None:
        value = parse_value(args.value)

    if attr is not None:
        candidate_eids = store.entities_for(attr)
        if eids is not None:
            candidate_eids = [e for e in candidate_eids if e in eids]
        candidates = (
            rec for eid in candidate_eids for rec in store.active.get((eid, attr), ())
        )
    else:
        candidates = store.get_active()

    rows: list[Record] = []
    for rec in candidates:
        if eids is not None and rec["e"] not in eids:
            continue
        if value is not None and serialize(rec["v"]) != serialize(value):
            continue
        rows.append(rec)

    if args.json:
        emit_jsonl(rows)
    else:
        emit_facts(rows, args.compact)
    return 0


def cmd_new(store: Store, args: argparse.Namespace) -> int:
    eid = store.next_id(start=args.start_id)
    pairs = args.pairs

    if len(pairs) % 2 != 0:
        raise ValueError(
            f"expected attr/value pairs, got an odd number of arguments ({len(pairs)})"
        )
    if not pairs:
        raise ValueError("nothing to assert; provide attr/value pairs")

    validated_attrs: list[tuple[str, Any]] = []
    seen: dict[str, list[Any]] = {}  # attr -> values asserted in this command
    for i in range(0, len(pairs), 2):
        raw_attr, raw_val = pairs[i], pairs[i + 1]
        try:
            attr = attr_type(raw_attr)
        except argparse.ArgumentTypeError as exc:
            raise ValueError(str(exc)) from exc

        val = store.resolve_ref(attr, parse_value(raw_val))

        # Schema enforcement on initial attributes
        # For 'new', we ignore cardinality because it's a new entity.
        store.validate_triplet(eid, attr, val, ignore_cardinality=True)

        # Enforce :cardinality/one within this command and dedupe repeats
        prev_vals = seen.setdefault(attr, [])
        if any(serialize(prev) == serialize(val) for prev in prev_vals):
            continue  # exact duplicate — skip
        if prev_vals and store.get_schema(attr).get(SCHEMA_CARDINALITY) == ":cardinality/one":
            raise ValueError(
                f"attribute {attr!r} has :cardinality/one but was given "
                f"multiple different values"
            )
        prev_vals.append(val)
        validated_attrs.append((attr, val))

    ops: list[tuple[str, str, str, Any]] = []
    for attr, value in validated_attrs:
        ops.append(("+", eid, attr, value))

    entries = store.append_batch(ops)
    tx = entries[0]["tx"]
    if args.json:
        emit_jsonl(entries)
    else:
        print(f"tx={tx} id={eid}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eavy",
        description="Store and query Datomic-style EAV (entity, attribute, value) triplets.",
    )
    parser.add_argument(
        "-V", "--version", action="version", version=f"%(prog)s {VERSION}"
    )
    parser.add_argument(
        "-d",
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"path to store file (default: {DEFAULT_DB}, or EAVY_DB)",
    )
    parser.add_argument(
        "--json", action="store_true", help="emit machine-readable JSON output"
    )
    parser.add_argument("--compact", action="store_true", help="Compact output")

    sub = parser.add_subparsers(dest="command", required=True)

    p_put = sub.add_parser("put", help="Assert an EAV triplet")

    p_put.add_argument("entity", help="entity ID or :db/ident alias")
    p_put.add_argument(
        "attr", type=attr_type, help="attribute keyword (e.g., :user/name)"
    )

    p_put.add_argument("value", help="JSON literal or string value")
    p_put.set_defaults(func=cmd_put)

    p_get = sub.add_parser(
        "get", help="Retrieve active values for one or more entities"
    )
    p_get.add_argument(
        "args",
        nargs="+",
        metavar="EID",
        help="entity ID(s) or :db/ident alias(es)",
    )

    p_get.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )

    p_get.set_defaults(func=cmd_get)

    p_retract = sub.add_parser("retract", help="Retract EAV fact(s)")
    p_retract.add_argument("entity", help="entity ID or :db/ident alias")
    p_retract.add_argument(
        "attr",
        nargs="?",
        type=attr_type,
        help="attribute keyword; omit to retract all attributes",
    )
    p_retract.add_argument(
        "value",
        nargs="?",
        help="JSON literal or string value; omit to retract all values for attr",
    )
    p_retract.set_defaults(func=cmd_retract)

    p_find = sub.add_parser("find", help="Find facts matching filters")
    p_find.add_argument(
        "attr",
        nargs="?",
        type=attr_type,
        help="optional attribute filter (e.g. :person/name)",
    )
    p_find.add_argument(
        "--entity",
        "-e",
        help="filter by entity ID or :db/ident alias (comma-separated for multiple)",
    )
    p_find.add_argument("--value", "-v", help="filter by value")
    p_find.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )

    p_find.set_defaults(func=cmd_find)

    p_new = sub.add_parser(
        "new", help="Allocate a new entity ID and assert initial facts"
    )
    p_new.add_argument(
        "pairs",
        nargs="*",
        metavar="ATTR VALUE",
        help="attr/value pairs (alternating attribute and value); put options before the pairs",
    )
    p_new.add_argument(
        "--start-id", type=int, default=1, help="minimum numeric ID when DB is empty"
    )
    p_new.set_defaults(func=cmd_new)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    store = Store(args.db)

    try:
        return args.func(store, args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
