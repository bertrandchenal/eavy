#!/usr/bin/env python3
"""eavy: store and query Datomic-style EAV (entity, attribute, value) triplets."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timezone
from bisect import bisect_left, bisect_right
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
SCHEMA_TYPE = ":schema/type"
SCHEMA_CARDINALITY = ":schema/cardinality"
SCHEMA_DOC = ":schema/doc"
SCHEMA_ATTR = ":schema/attr"
ATTR_RE = re.compile(r"^:[a-z0-9._-]+/[a-z0-9._-]+$")
VALID_TYPES = {":type/str", ":type/int", ":type/float", ":type/bool", ":type/ref"}
VALID_CARDINALITIES = {":cardinality/one", ":cardinality/many"}
ALL_SCHEMA_ATTRS = {SCHEMA_TYPE, SCHEMA_CARDINALITY, SCHEMA_DOC, SCHEMA_ATTR}


def parse_value(raw: str) -> Any:
    """Parse JSON literals when possible; fall back to the raw string."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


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
        ":type/ref": lambda v: isinstance(v, str)
        or (isinstance(v, dict) and set(v.keys()) == {"ref"}),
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


def query_attr_type(raw: str) -> str:
    """Allow '?' wildcard for query; otherwise enforce :namespace/name."""
    if raw == "?":
        return raw
    return attr_type(raw)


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

        First pass builds `records`, `active` and `max_id`; second pass builds
        the derived indexes from the net-active facts.
        """
        self.ident_map = {}
        for rec in records:
            if self._as_of is not None and rec["tx"] > self._as_of:
                break
            self._track_max_id(rec)
            self.records.append(rec)
            self._apply_active(rec)
        active_recs = list(chain.from_iterable(self.active.values()))
        self.index = sorted({(rec["a"], rec["e"]) for rec in active_recs})
        for rec in active_recs:
            if rec["a"] == ATTR_IDENT:
                self._apply_ident(rec)

    def _track_max_id(self, rec: Record) -> None:
        self.max_id = max(self.max_id, rec["e"])

    def _apply_active(self, rec: Record) -> None:
        key = (
            rec["e"],
            rec["a"],
        )
        if rec["op"] == "+":
            self.active.setdefault(key, []).append(rec)
        elif rec["op"] == "-":
            edited = [el for el in self.active.get(key, []) if not same_val(rec, el)]
            if edited:
                self.active[key] = edited
            else:
                self.active.pop(key, None)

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
    def get_records(self) -> list[Record]:
        return self.records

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
        if not schema:
            raise ValueError(
                f"attribute {attr!r} has no schema; define it first with 'schema set'"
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
            if current_val is not None and current_val != value:
                retractions.append(("-", entity, attr, current_val))

        return retractions


def cmd_schema_set(store: Store, args: argparse.Namespace) -> int:
    attr = args.attr

    if args.type and args.type not in VALID_TYPES:
        print(
            f"Error: invalid type {args.type!r}. Must be one of {VALID_TYPES}",
            file=sys.stderr,
        )
        return 2
    if args.cardinality and args.cardinality not in VALID_CARDINALITIES:
        print(
            f"Error: invalid cardinality {args.cardinality!r}. Must be one of {VALID_CARDINALITIES}",
            file=sys.stderr,
        )
        return 2

    store.load()
    eid = store.schema_eid(attr)
    is_new = eid is None
    if eid is None:
        eid = store.next_id()
    current_schema = store.get_schema(attr)

    ops: list[tuple[str, str, str, Any]] = []
    if is_new:
        ops.append(("+", eid, SCHEMA_ATTR, attr))

    updates: list[tuple[str, Any]] = []
    if args.type:
        updates.append((SCHEMA_TYPE, args.type))
    if args.cardinality:
        updates.append((SCHEMA_CARDINALITY, args.cardinality))
    if args.doc:
        updates.append((SCHEMA_DOC, args.doc))

    for s_attr, val in updates:
        if s_attr in current_schema and current_schema[s_attr] != val:
            ops.append(("-", eid, s_attr, current_schema[s_attr]))
        if current_schema.get(s_attr) != val or is_new:
            ops.append(("+", eid, s_attr, val))

    if ops:
        store.append_batch(ops)
        print(f"Schema updated for {attr} (e={eid})")
    else:
        print(f"Schema unchanged for {attr} (e={eid})")
    return 0


def cmd_schema_show(store: Store, args: argparse.Namespace) -> int:
    if args.as_of is not None:
        store = store.as_of(args.as_of)
    store.load()

    schema_records = []
    for eid in store.entities_for(SCHEMA_ATTR):
        defs = store.schema_defs(eid)
        if args.namespace:
            defined = defs.get(SCHEMA_ATTR, "")
            if not defined.startswith(f":{args.namespace}/"):
                continue
        for attr in defs:
            schema_records.extend(store.active.get((eid, attr), ()))

    if getattr(args, "json", False):
        emit_jsonl(schema_records)
    else:
        emit_facts(schema_records, args.compact)
    return 0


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
    entity = args.entity
    value = parse_value(args.value)
    attr = args.attr

    try:
        retractions = store.validate_triplet(entity, attr, value)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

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
    entity = args.entity
    rows = [
        rec
        for rec in store.get_active()
        if rec["e"] == entity and (args.attr is None or rec["a"] == args.attr)
    ]

    if args.json:
        emit_jsonl(rows)
        return 0
    if not rows:
        return 1
    emit_facts(rows, args.compact)
    return 0


def cmd_retract(store: Store, args: argparse.Namespace) -> int:
    entity = args.entity
    attr = args.attr
    value = args.value

    if attr is not None and value is not None:
        # Retract a specific fact: (entity, attr, value)
        parsed = parse_value(value)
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


def cmd_query(store: Store, args: argparse.Namespace) -> int:
    if args.as_of is not None:
        store = store.as_of(args.as_of)
    e_pat = args.entity
    a_pat = args.attr
    v_pat = args.value
    v_parsed = None if v_pat in (None, "?") else parse_value(v_pat)

    if e_pat != "?":
        e_pat = store.resolve(e_pat)

    if e_pat == "?" and a_pat != "?":
        candidates = (
            rec
            for eid in store.entities_for(a_pat)
            for rec in store.active.get((eid, a_pat), ())
        )
    else:
        candidates = store.get_active()

    rows: list[Record] = []
    for rec in candidates:
        if e_pat != "?" and rec["e"] != e_pat:
            continue
        if a_pat != "?" and rec["a"] != a_pat:
            continue
        if v_pat is not None and v_pat != "?" and rec["v"] != v_parsed:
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
    for i in range(0, len(pairs), 2):
        raw_attr, raw_val = pairs[i], pairs[i + 1]
        try:
            attr = attr_type(raw_attr)
        except argparse.ArgumentTypeError as exc:
            raise ValueError(str(exc)) from exc

        val = parse_value(raw_val)

        # Schema enforcement on initial attributes
        # For 'new', we ignore cardinality because it's a new entity.
        store.validate_triplet(eid, attr, val, ignore_cardinality=True)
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

    # Schema commands
    p_schema = sub.add_parser("schema", help="Manage database schema")
    p_schema_sub = p_schema.add_subparsers(dest="schema_command", required=True)

    p_schema_set = p_schema_sub.add_parser("set", help="Define an attribute's schema")
    p_schema_set.add_argument(
        "attr", type=attr_type, help="attribute keyword (e.g., :user/name)"
    )
    p_schema_set.add_argument("--type", choices=VALID_TYPES, help="expected type")
    p_schema_set.add_argument(
        "--cardinality", choices=VALID_CARDINALITIES, help="cardinality"
    )
    p_schema_set.add_argument("--doc", help="documentation string")
    p_schema_set.set_defaults(func=cmd_schema_set)

    p_schema_show = p_schema_sub.add_parser("show", help="Show attribute definitions")
    p_schema_show.add_argument("namespace", nargs="?", help="filter by namespace")
    p_schema_show.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )
    p_schema_show.set_defaults(func=cmd_schema_show)

    p_put = sub.add_parser("put", help="Assert an EAV triplet")

    p_put.add_argument("entity", type=int, help="entity ID (e.g., 42)")
    p_put.add_argument(
        "attr", type=attr_type, help="attribute keyword (e.g., :user/name)"
    )

    p_put.add_argument("value", help="JSON literal or string value")
    p_put.set_defaults(func=cmd_put)

    p_get = sub.add_parser("get", help="Retrieve active values for an entity")
    p_get.add_argument("entity", type=int, help="entity ID")
    p_get.add_argument(
        "attr", nargs="?", type=attr_type, help="optional attribute filter"
    )

    p_get.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )

    p_get.set_defaults(func=cmd_get)

    p_retract = sub.add_parser("retract", help="Retract EAV fact(s)")
    p_retract.add_argument("entity", type=int, help="entity ID")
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

    p_query = sub.add_parser(
        "query", help="Match active EAV triplets using '?' wildcards"
    )
    p_query.add_argument(
        "entity", nargs="?", default="?", help="entity ID, :db/ident alias or '?'"
    )
    p_query.add_argument(
        "attr", type=query_attr_type, nargs="?", default="?", help="attribute or '?'"
    )

    p_query.add_argument("value", nargs="?", default="?", help="value or '?'")
    p_query.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )

    p_query.set_defaults(func=cmd_query)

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
