#!/usr/bin/env python3
"""eavy: store and query Datomic-style EAV (entity, attribute, value) triplets."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(os.environ.get("EAVY_DB", "./.eavy/store.jsonl")).expanduser()
VERSION = "0.1.0"

# Datomic-style attribute keywords
ATTR_IDENT = ":db/ident"
ATTR_ENTITY_KIND = ":entity/kind"
ATTR_SCHEMA_TYPE = ":schema/type"
ATTR_SCHEMA_CARDINALITY = ":schema/cardinality"
ATTR_SCHEMA_DOC = ":schema/doc"


def parse_value(raw: str) -> Any:
    """Parse JSON literals when possible; fall back to the raw string."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


ATTR_RE = re.compile(r"^:[a-z0-9._-]+/[a-z0-9._-]+$")

VALID_TYPES = {":type/str", ":type/int", ":type/float", ":type/bool", ":type/ref"}
VALID_CARDINALITIES = {":cardinality/one", ":cardinality/many"}
SCHEMA_ATTRS = {ATTR_SCHEMA_TYPE, ATTR_SCHEMA_CARDINALITY, ATTR_SCHEMA_DOC}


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


class Store:
    """Encapsulate log loading and active record management."""

    def __init__(self, db_path: Path):
        self.db_path = db_path

    @cache
    def get_records(self) -> list[dict[str, Any]]:
        """Read all transaction records from the JSONL store."""
        if not self.db_path.exists():
            return []
        records: list[dict[str, Any]] = []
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
        return records

    @cache
    def get_active(self, as_of: int | None = None) -> list[dict[str, Any]]:
        """Fold transaction records up to `as_of` into currently asserted log entries."""
        active: dict[tuple[str, str, str], dict[str, Any]] = {}
        for rec in self.get_records():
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
                    "t": rec.get("t"),
                }
            elif rec["op"] == "-":
                active.pop(key, None)
        return [active[k] for k in sorted(active)]

    def resolve(self, token: str, as_of: int | None = None) -> str:
        """Resolve a :db/ident alias to its canonical entity ID if present."""
        ident_map: dict[str, str] = {}
        active = self.get_active(as_of=as_of)
        for rec in active:
            if rec.get("a") == ATTR_IDENT and isinstance(rec.get("v"), str):
                ident_map[rec["v"]] = str(rec["e"])
        return ident_map.get(token, token)

    def get_schema(self, attr: str, as_of: int | None = None) -> dict[str, Any]:
        """Retrieve current schema definitions for a specific attribute."""
        active = self.get_active(as_of=as_of)
        eid_to_attr: dict[str, str] = {}
        attr_to_eid: dict[str, str] = {}
        for rec in active:
            if (
                rec["a"] == ATTR_IDENT
                and isinstance(rec["v"], str)
                and rec["v"].startswith(":")
            ):
                eid = str(rec["e"])
                eid_to_attr[eid] = rec["v"]
                attr_to_eid[rec["v"]] = eid

        schema_map: dict[str, dict[str, Any]] = {}
        for rec in active:
            if rec["a"] not in SCHEMA_ATTRS:
                continue
            eid = str(rec["e"])
            attr_name = eid_to_attr.get(eid, eid)
            schema_map.setdefault(attr_name, {})[rec["a"]] = rec["v"]

        return dict(schema_map.get(attr, {}))

    def next_id(self, start: int = 1) -> str:
        """Allocate the next numeric entity ID across the transaction log."""
        max_id = start - 1
        for rec in self.get_records():
            raw_e = str(rec.get("e", ""))
            if raw_e.isdigit():
                max_id = max(max_id, int(raw_e))
        return str(max_id + 1)

    def append_batch(
        self, ops: list[tuple[str, str, str, Any]]
    ) -> list[dict[str, Any]]:
        """Append multiple (+ / -) assertions under a single shared tx ID."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        records = self.get_records()
        tx = (records[-1]["tx"] + 1) if records else 1
        t = datetime.now(timezone.utc).isoformat()
        entries = [
            {"tx": tx, "op": op, "e": entity, "a": attr, "v": value, "t": t}
            for op, entity, attr, value in ops
        ]
        with self.db_path.open("a", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
        # Clear caches since the log on disk has changed
        self.get_records.cache_clear()
        self.get_active.cache_clear()
        return entries

    def validate_triplet(
        self, entity: str, attr: str, value: Any, ignore_cardinality: bool = False
    ) -> list[tuple[str, str, str, Any]]:
        """
        Enforce schema type and cardinality constraints.
        Returns a list of required retractions.
        """
        schema = self.get_schema(attr)

        # 1. Type Checking
        check_type(schema.get(ATTR_SCHEMA_TYPE), value)

        # 2. Cardinality Checking
        retractions = []
        if (
            not ignore_cardinality
            and schema.get(ATTR_SCHEMA_CARDINALITY) == ":cardinality/one"
        ):
            active = self.get_active()
            current_val = next(
                (rec["v"] for rec in active if rec["e"] == entity and rec["a"] == attr),
                None,
            )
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

    # We need the mapping to see if it's new and find the EID
    active = store.get_active()
    eid_to_attr: dict[str, str] = {}
    attr_to_eid: dict[str, str] = {}
    for rec in active:
        if (
            rec["a"] == ATTR_IDENT
            and isinstance(rec["v"], str)
            and rec["v"].startswith(":")
        ):
            eid = str(rec["e"])
            eid_to_attr[eid] = rec["v"]
            attr_to_eid[rec["v"]] = eid

    schema_map: dict[str, dict[str, Any]] = {}
    for rec in active:
        if rec["a"] not in SCHEMA_ATTRS:
            continue
        eid = str(rec["e"])
        attr_name = eid_to_attr.get(eid, eid)
        schema_map.setdefault(attr_name, {})[rec["a"]] = rec["v"]

    is_new = attr not in attr_to_eid
    eid = attr_to_eid.get(attr) or store.next_id()
    current_schema = schema_map.get(attr, {})

    ops: list[tuple[str, str, str, Any]] = []
    if is_new:
        ops.append(("+", eid, ATTR_IDENT, attr))

    updates: list[tuple[str, Any]] = []
    if args.type:
        updates.append((ATTR_SCHEMA_TYPE, args.type))
    if args.cardinality:
        updates.append((ATTR_SCHEMA_CARDINALITY, args.cardinality))
    if args.doc:
        updates.append((ATTR_SCHEMA_DOC, args.doc))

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
    active = store.get_active(as_of=args.as_of)

    # We need a full index to find which EIDs are schema-related
    eid_to_attr: dict[str, str] = {}
    attr_to_eid: dict[str, str] = {}
    for rec in active:
        if (
            rec["a"] == ATTR_IDENT
            and isinstance(rec["v"], str)
            and rec["v"].startswith(":")
        ):
            eid = str(rec["e"])
            eid_to_attr[eid] = rec["v"]
            attr_to_eid[rec["v"]] = eid

    schema_map: dict[str, dict[str, Any]] = {}
    for rec in active:
        if rec["a"] not in SCHEMA_ATTRS:
            continue
        eid = str(rec["e"])
        attr_name = eid_to_attr.get(eid, eid)
        schema_map.setdefault(attr_name, {})[rec["a"]] = rec["v"]

    results = []
    selected_eids: set[str] = set()
    for attr, defs in sorted(schema_map.items()):
        if args.namespace and not attr.startswith(f":{args.namespace}/"):
            continue
        results.append({"attr": attr, **defs})
        if attr in attr_to_eid:
            selected_eids.add(attr_to_eid[attr])

    if getattr(args, "json", False):
        schema_records = [
            rec
            for rec in active
            if str(rec["e"]) in selected_eids
            and (rec["a"] == ATTR_IDENT or rec["a"] in SCHEMA_ATTRS)
        ]
        emit_jsonl(schema_records)
    else:
        for res in results:
            print(f"{res['attr']}: {res}")
    return 0


def emit_jsonl(records: list[dict[str, Any]]) -> None:
    """Emit log-compatible JSONL records (one JSON object per line)."""
    for rec in records:
        print(json.dumps(rec, separators=(",", ":")))


def emit(payload: Any, as_json: bool) -> None:

    if as_json:
        print(json.dumps(payload, indent=2))
    elif isinstance(payload, list):
        for row in payload:
            if isinstance(row, dict):
                print(f"{row['e']}\t{row['a']}\t{json.dumps(row['v'])}")
            else:
                print(row)
    else:
        print(payload)


def cmd_put(store: Store, args: argparse.Namespace) -> int:
    entity = store.resolve(args.entity)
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
    entity = store.resolve(args.entity)
    rows = [
        rec
        for rec in store.get_active(as_of=args.as_of)
        if rec["e"] == entity and (args.attr is None or rec["a"] == args.attr)
    ]

    if args.json:
        emit_jsonl(rows)
        return 0
    if not rows:
        return 1
    for rec in rows:
        print(f"{rec['a']}\t{json.dumps(rec['v'])}")
    return 0


def cmd_retract(store: Store, args: argparse.Namespace) -> int:
    entity = store.resolve(args.entity)
    value = parse_value(args.value)
    entry = store.append_batch([("-", entity, args.attr, value)])[-1]
    if args.json:
        emit_jsonl([entry])
    else:
        print(f"tx={entry['tx']} - {entry['e']} {entry['a']} {json.dumps(entry['v'])}")
    return 0


def cmd_query(store: Store, args: argparse.Namespace) -> int:
    e_pat = args.entity
    a_pat = args.attr
    v_pat = args.value
    v_parsed = None if v_pat in (None, "?") else parse_value(v_pat)

    if e_pat != "?":
        e_pat = store.resolve(e_pat)

    rows: list[dict[str, Any]] = []
    for rec in store.get_active(as_of=args.as_of):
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
        for rec in rows:
            print(f"{rec['e']}\t{rec['a']}\t{json.dumps(rec['v'])}")
    return 0


def cmd_new(store: Store, args: argparse.Namespace) -> int:
    eid = store.next_id(start=args.start_id)

    validated_attrs: list[tuple[str, Any]] = []
    for raw_attr, raw_val in args.attr:
        try:
            attr = attr_type(raw_attr)
        except argparse.ArgumentTypeError as exc:
            raise ValueError(str(exc)) from exc

        val = parse_value(raw_val)

        # Schema enforcement on initial attributes
        # For 'new', we ignore cardinality because it's a new entity.
        store.validate_triplet(eid, attr, val, ignore_cardinality=True)
        validated_attrs.append((attr, val))

    ops: list[tuple[str, str, str, Any]] = [
        ("+", eid, ATTR_ENTITY_KIND, args.kind),
    ]
    if args.ident:
        ops.append(("+", eid, ATTR_IDENT, args.ident))
    for attr, value in validated_attrs:
        ops.append(("+", eid, attr, value))

    entries = store.append_batch(ops)
    tx = entries[0]["tx"]
    if args.json:
        emit_jsonl(entries)
    else:
        ident_part = f" ({args.ident})" if args.ident else ""
        print(f"tx={tx} id={eid} kind={args.kind}{ident_part}")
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

    p_put.add_argument("entity", help="entity ID (e.g., 42 or user:ada)")
    p_put.add_argument(
        "attr", type=attr_type, help="attribute keyword (e.g., :user/name)"
    )

    p_put.add_argument("value", help="JSON literal or string value")
    p_put.set_defaults(func=cmd_put)

    p_get = sub.add_parser("get", help="Retrieve active values for an entity")
    p_get.add_argument("entity", help="entity ID")
    p_get.add_argument(
        "attr", nargs="?", type=attr_type, help="optional attribute filter"
    )

    p_get.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )

    p_get.set_defaults(func=cmd_get)

    p_retract = sub.add_parser("retract", help="Retract an EAV triplet")
    p_retract.add_argument("entity", help="entity ID")
    p_retract.add_argument("attr", type=attr_type, help="attribute keyword")

    p_retract.add_argument("value", help="JSON literal or string value to retract")
    p_retract.set_defaults(func=cmd_retract)

    p_query = sub.add_parser(
        "query", help="Match active EAV triplets using '?' wildcards"
    )
    p_query.add_argument("entity", help="entity ID or '?'")
    p_query.add_argument("attr", type=query_attr_type, help="attribute or '?'")

    p_query.add_argument("value", nargs="?", default="?", help="value or '?'")
    p_query.add_argument(
        "--as-of", type=int, default=None, help="transaction ID upper bound"
    )

    p_query.set_defaults(func=cmd_query)

    p_new = sub.add_parser(
        "new", help="Allocate a new entity ID and assert initial facts"
    )
    p_new.add_argument("kind", help="entity kind/type (e.g., user, org, note)")
    p_new.add_argument(
        "--ident", default=None, help="optional :db/ident alias (e.g., user:ada)"
    )
    p_new.add_argument(
        "--attr",
        nargs=2,
        action="append",
        default=[],
        metavar=("ATTR", "VALUE"),
        help="initial attribute/value pair (repeatable)",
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
