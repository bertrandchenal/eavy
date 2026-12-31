#!/usr/bin/env python3
"""eavy: store and query Datomic-style EAV (entity, attribute, value) triplets."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
import time
import urllib.parse
import uuid
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from bisect import bisect_left, bisect_right, insort
from functools import wraps, partial
from itertools import chain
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


# Crockford Base32 + UUIDv7 id encoding
CROCKFORD_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
CROCKFORD_DECODE = {ch: i for i, ch in enumerate(CROCKFORD_ALPHABET)}
CROCKFORD_DECODE.update({ch.upper(): i for i, ch in enumerate(CROCKFORD_ALPHABET)})
CROCKFORD_DECODE.update({"O": 0, "o": 0, "I": 1, "i": 1, "L": 1, "l": 1})


def uuid7() -> uuid.UUID:
    """Generate an RFC 9562 UUIDv7 as a uuid.UUID (pre-3.14 stdlib fallback)."""
    ms = time.time_ns() // 1_000_000
    rand = bytearray(os.urandom(10))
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


def encode_tx(u: uuid.UUID) -> str:
    """Encode a UUID as a normal (time-first) Crockford tx string."""
    return to_crockford32(u.int)


def encode_eid(u: uuid.UUID) -> str:
    """Encode a UUID as a reversed (random-first) Crockford eid string."""
    return to_crockford32(u.int)[::-1]


def decode_eid(s: str) -> uuid.UUID:
    """Decode a reversed Crockford eid string back into a UUID."""
    return from_crockford32(s[::-1])


def new_tx() -> str:
    return encode_tx(uuid7())


def new_eid() -> str:
    return encode_eid(uuid7())


def tx_boundary_from_iso(iso: str) -> str:
    """Convert an ISO 8601 timestamp to a tx boundary (Crockford) for --as-of."""
    s = iso.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ms = int(dt.timestamp() * 1000)
    return to_crockford32(((ms + 1) << 80) - 1)


def display_value(store: Store, attr: str, value: Any) -> str:
    """Human-readable value; ref values are shown as a 6-char eid prefix."""
    if (
        store is not None
        and isinstance(value, str)
        and store.get_schema(attr).get(SCHEMA_TYPE) == ":type/ref"
    ):
        return value[:6]
    return json.dumps(value, ensure_ascii=False)


def is_builtin_attr(attr: str) -> bool:
    """Built-in attributes (:db/*) are writable without a schema."""
    return attr.startswith(BUILTIN_NAMESPACES)


def validator(ctor: Callable[[str], Any], v: Any) -> bool:
    """True if `v` is a str that `ctor` accepts (raises ValueError otherwise)
    and whose result is truthy."""
    if not isinstance(v, str):
        return False
    try:
        return bool(ctor(v))
    except ValueError:
        return False


is_timestamp = partial(validator, datetime.fromisoformat)
is_date = partial(validator, date.fromisoformat)
is_uuid = partial(validator, uuid.UUID)
is_uri = partial(validator, lambda x: bool(urllib.parse.urlparse(x).scheme))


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
        ":type/ref": lambda v: isinstance(v, str) and len(v) == 26,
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

    def __init__(self, db_path: Path, as_of: str | None = None):
        self.db_path = db_path
        self._as_of = as_of  # tx upper bound (None = latest)
        self.records: list[Record] = []  # parsed records
        self.active: dict[tuple[str, str], list[Record]] = {}  # live triplets
        self.ident_map: dict[str, str] = {}  # :db/ident -> eid
        self.index: list[tuple[str, str]] = []  # sorted (attr, ent) pairs
        self.eids: list[str] = []  # sorted distinct entity ids (maintained)
        self._loaded = False

    def read(self, records: Iterable[Record]) -> None:
        """Fold parsed records into the in-memory state (stop at `as_of`).

        `active`, `index` and `ident_map` are maintained incrementally by
        `_apply_active`.
        """
        for rec in records:
            if self._as_of is not None and rec["tx"] > self._as_of:
                break
            e = rec["e"]
            i = bisect_left(self.eids, e)
            if i == len(self.eids) or self.eids[i] != e:
                insort(self.eids, e)
            self.records.append(rec)
            self._apply_active(rec)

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
    def as_of(self, tx: str) -> "Store":
        """New Store replaying this instance's records up to `tx` (no re-read)."""
        child = Store(self.db_path, as_of=tx)
        child._loaded = True
        child.read(self.records)
        return child

    @loaded
    def get_active(self) -> Iterable[Record]:
        return chain.from_iterable(self.active.values())

    @loaded
    def entities_for(self, attr: str) -> list[str]:
        """Entity IDs having `attr`, in ascending (encoded) order."""
        lo = bisect_left(self.index, (attr, ""))
        hi = bisect_right(self.index, (attr, "\uffff"))
        return [eid for _, eid in self.index[lo:hi]]

    @loaded
    def resolve(self, token: str) -> str:
        """Resolve an entity token (alias, UUID, full eid, or prefix) to an eid.

        A :db/ident alias resolves to its canonical eid; a standard UUID or a
        full Crockford eid resolves directly; a unique prefix resolves to the
        matching eid; ambiguous or unknown tokens are rejected.
        """
        eid = self.ident_map.get(token)
        if eid is not None:
            return eid
        try:
            return encode_eid(uuid.UUID(token))
        except ValueError:
            pass
        if len(token) == 26:
            try:
                decode_eid(token)
                return token
            except ValueError:
                pass
        lo = bisect_left(self.eids, token)
        hi = bisect_left(self.eids, token + "\uffff")
        matches = self.eids[lo:hi]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"ambiguous entity prefix {token!r}")
        raise ValueError(f"unknown entity {token!r}")

    @loaded
    def resolve_ref(self, attr: str, value: Any) -> Any:
        """Resolve a :type/ref value to an eid string; pass through otherwise."""
        schema = self.get_schema(attr)
        if schema.get(SCHEMA_TYPE) != ":type/ref":
            return value
        if isinstance(value, str):
            return self.resolve(value)
        raise ValueError(f"invalid ref value {value!r} for {attr!r}")

    @loaded
    def schema_eid(self, attr: str) -> str | None:
        """Entity ID defining `attr`, or None if `attr` has no schema."""
        for eid in self.entities_for(SCHEMA_ATTR):
            for rec in self.active.get((eid, SCHEMA_ATTR), ()):
                if rec["v"] == attr:
                    return eid
        return None

    @loaded
    def schema_defs(self, eid: str) -> Record:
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
    def append_batch(self, ops: list[tuple[str, str, str, Any]]) -> list[Record]:
        """Append multiple (+ / -) assertions under a single shared tx ID."""
        tx = new_tx()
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
        self, entity: str, attr: str, value: Any, ignore_cardinality: bool = False
    ) -> list[tuple[str, str, str, Any]]:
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


def emit_facts(rows: list[Record], compact=False, store=None) -> None:
    """Print facts grouped by (namespace, entity): '<eid-prefix>:<ns>/  key=value ...'.

    The namespace and key come from each row's attribute (':person/age' ->
    ns='person', key='age'); the leading ':' is dropped. Entities have no kind
    of their own, so a multi-namespace entity is split into one line per
    namespace. `eid` is shown as a 6-char prefix and ref values as prefixes.
    """
    groups: dict[tuple[str, str], list[tuple[str, Any, str]]] = {}
    for rec in rows:
        a = rec["a"]
        if a.startswith(":") and "/" in a:
            ns, name = a.split("/", 1)
            ns = ns.lstrip(":")
        else:
            ns, name = "", a
        groups.setdefault((ns, rec["e"]), []).append((name, rec["v"], a))

    sep = "  " if compact else "\n  "
    for (ns, eid), items in sorted(groups.items(), key=fact_group_order):
        ref = f"{eid[:6]}:{ns}/" if ns else eid[:6]
        pairs = sep.join(
            f"{k}={display_value(store, a, v)}"
            for k, v, a in sorted(items, key=lambda kv: kv[0])
        )
        print(f"{ref}{sep}{pairs}")


HELP_ORDER = ["overview", "put", "get", "match", "new", "retract", "schema", "advanced"]


def cmd_help(store: Store, args: argparse.Namespace) -> int:
    topic = args.topic or "overview"
    if topic == "all":
        sections = [
            textwrap.dedent(HELP_TOPICS[name]).strip() for name in HELP_ORDER
        ]
        print("\n\n---\n\n".join(sections))
        return 0
    text = HELP_TOPICS.get(topic)
    if text is None:
        known = ", ".join(sorted(set(HELP_TOPICS) | {"all"}))
        print(
            f"error: unknown help topic {topic!r}; known topics: {known}",
            file=sys.stderr,
        )
        return 2
    print(textwrap.dedent(text).strip())
    return 0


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
        if not args.json:
            print("(no-op: value already present)")
        return 0

    ops = retractions + [("+", entity, attr, value)]

    # Batch all operations (retracts + assertion)
    entries = store.append_batch(ops)
    entry = entries[-1]

    if args.json:
        emit_jsonl([entry])
    else:
        eid = entry["e"][:6]
        print(f"+ {eid} {entry['a']} {display_value(store, entry['a'], entry['v'])}")
    return 0


def cmd_get(store: Store, args: argparse.Namespace) -> int:
    tokens = list(args.args)
    if not tokens:
        if sys.stdin.isatty():
            print(
                "error: no entity ids given (pass EIDs or pipe them in)",
                file=sys.stderr,
            )
            return 2
        tokens = sys.stdin.read().split()
        if not tokens:
            print("error: no entity ids given (stdin was empty)", file=sys.stderr)
            return 2
    eids = {store.resolve(tok) for tok in tokens}
    if args.as_of is not None:
        store = store.as_of(tx_boundary_from_iso(args.as_of))
    rows = [rec for rec in store.get_active() if rec["e"] in eids]

    if args.json:
        emit_jsonl(rows)
        return 0
    if not rows:
        return 1
    emit_facts(rows, args.compact, store)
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
            eid = entry["e"][:6]
            print(
                f"- {eid} {entry['a']} {display_value(store, entry['a'], entry['v'])}"
            )
    return 0


def cmd_match(store: Store, args: argparse.Namespace) -> int:
    attr = args.attr
    eids = None
    if args.entity is not None:
        eids = {store.resolve(tok) for tok in args.entity.split(",")}
    value = None
    if args.value is not None:
        value = parse_value(args.value)
        if attr is not None:
            try:
                value = store.resolve_ref(attr, value)
            except ValueError:
                pass
    if args.as_of is not None:
        store = store.as_of(tx_boundary_from_iso(args.as_of))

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

    if args.list_ids:
        for eid in sorted({rec["e"] for rec in rows}):
            print(eid[:6])
        return 0

    if args.json:
        emit_jsonl(rows)
    else:
        emit_facts(rows, args.compact, store)
    return 0


def cmd_new(store: Store, args: argparse.Namespace) -> int:
    eid = new_eid()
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
        if (
            prev_vals
            and store.get_schema(attr).get(SCHEMA_CARDINALITY) == ":cardinality/one"
        ):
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
    if args.json:
        emit_jsonl(entries)
    else:
        print(f"id={eid[:6]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eavy",
        description="Store and query Datomic-inspired EAV (entity, attribute, value) triplets.",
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
        nargs="*",
        metavar="EID",
        help="entity ID(s) or :db/ident alias(es); read from stdin when omitted",
    )

    p_get.add_argument(
        "--as-of", type=str, default=None, help="ISO 8601 timestamp upper bound"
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

    p_match = sub.add_parser("match", help="Match facts by filters")
    p_match.add_argument(
        "attr",
        nargs="?",
        type=attr_type,
        help="optional attribute filter (e.g. :person/name)",
    )
    p_match.add_argument(
        "--entity",
        "-e",
        help="filter by entity ID or :db/ident alias (comma-separated for multiple)",
    )
    p_match.add_argument("--value", "-v", help="filter by value")
    p_match.add_argument(
        "--as-of", type=str, default=None, help="ISO 8601 timestamp upper bound"
    )
    p_match.add_argument(
        "--list-ids",
        "-l",
        action="store_true",
        help="print only the matching entity ids, one per line (for piping to 'get')",
    )

    p_match.set_defaults(func=cmd_match)

    p_new = sub.add_parser(
        "new", help="Allocate a new entity ID and assert initial facts"
    )
    p_new.add_argument(
        "pairs",
        nargs="*",
        metavar="ATTR VALUE",
        help="attr/value pairs (alternating attribute and value); put options before the pairs",
    )
    p_new.set_defaults(func=cmd_new)

    p_help = sub.add_parser("help", help="Show usage, concepts and topic help")
    p_help.add_argument(
        "topic",
        nargs="?",
        default=None,
        help="help topic (e.g. put, get, schema, advanced, all); omit for the overview",
    )
    p_help.set_defaults(func=cmd_help)
    return parser


HELP_TOPICS = {
    "overview": """
    eavy — a Datomic-inspired EAV (entity, attribute, value) store.

    A fact is a triplet (entity, attribute, value):
      entity     UUID/eid (shown as a 6-char prefix), or a :db/ident alias
      attribute  namespaced keyword :namespace/name (e.g. :person/name)
      value      JSON literal or string (refs shown as eid prefixes)

    Concepts:
      append-only log   every change is appended as transactions to a JSONL file
      schema as data    attributes are defined by entities holding :db/* facts
      cardinality       :cardinality/one keeps a single value per attribute
      idents            :db/ident aliases resolve to entity ids

    Built-in :db/ attributes are writable without a schema; every other
    attribute must have a schema first.

    Entities and transactions use UUIDv7 encoded as Crockford Base32. Human
    output shows a 6-char entity prefix; --json shows full values (including
    tx). --as-of takes an ISO 8601 timestamp.

    Sub-topics (eavy help <topic>):
      put, get, match, new, retract   the commands
      schema                         types, validation, refs, cardinality
      advanced                       --json, redirection, subsets, snapshots
    Use all (eavy help all) to print everything.
    """,
    "put": """
    eavy put ENTITY ATTR VALUE

    Assert a fact (entity, attribute, value).

      ENTITY  entity eid (6-char prefix or full), UUID, or :db/ident alias
      ATTR    :namespace/name keyword
      VALUE   JSON literal or string (parsed as JSON when possible)

    Examples:
      eavy put a1b2c3 :person/name "Rosalind Franklin"
      eavy put a1b2c3 :person/study Biology
      eavy put person-ada :person/name "Ada Lovelace"   # alias resolves to its entity id

    Cardinality:
      With :cardinality/one, putting a different value retracts the previous
      value in the same transaction, so only one value remains.
        eavy put a1b2c3 :person/name "R. Franklin"   # the old value is retracted
      Putting the exact same value again is a no-op (nothing is appended).

    Refs:
      For :type/ref attributes the value is resolved to an entity id on
      write (an eid prefix, full eid, UUID, or alias is accepted).
    """,
    "get": """
    eavy get [EID ...]

    Show all active facts for one or more entities (ids or aliases). With no
    EID arguments, reads entity ids from stdin (whitespace-separated), so you
    can pipe them in from another command.

    Examples:
      eavy get a1b2c3
      eavy get person-ada a1b2c3   # multiple entities
      eavy get a1b2c3 --as-of 2026-12-31T12:00:00Z   # view as of a time
      echo a1b2c3 d4e5f6 | eavy get                  # read ids from stdin
      eavy match :person/study -l | eavy get         # ids from match

    Facts are grouped by namespace (entity shown as a 6-char prefix):
      a1b2c3:person/
        name="Rosalind Franklin"
        study="Biology"

    --json emits JSONL records with full values. Exit status is 1 when no
    facts are found.
    """,
    "match": """
    eavy match [ATTR] [--entity EIDs] [--value VALUE] [--as-of ISO8601] [-l]

    Match facts by filters. All provided filters are ANDed; an omitted
    filter means no filter on that dimension.

    Examples:
      eavy match                         # everything
      eavy match :person/study           # filter by attribute
      eavy match --entity a1b2c3,person-ada   # filter by entity (comma-separated)
      eavy match --value Biology         # filter by value
      eavy match :person/name -e person-ada -v "Ada Lovelace"

    -l/--list-ids prints only the matching entity ids (6-char prefixes), one
    per line, ready to pipe into `get`:

      eavy match :person/study -l | eavy get

    --as-of takes an ISO 8601 timestamp. --json emits JSONL records with full
    values. --compact gives single-line output.
    """,
    "new": """
    eavy new ATTR VALUE [ATTR VALUE ...]

    Allocate a new entity id and assert initial facts as attr/value pairs.

    Examples:
      eavy new :person/name "Grace Hopper" :person/study Programming

      Define a schema (schema is data too):
        eavy new :db/attr :person/name :db/type :type/str \\
          :db/cardinality :cardinality/one :db/doc "Full name"

    Cardinality:
      With :cardinality/one, giving multiple different values for the same
      attribute in one `new` call is rejected.

    Prints: id=<6-char prefix> (use --json for the full id).
    """,
    "retract": """
    eavy retract ENTITY [ATTR [VALUE]]

    Retract facts (remove assertions).

    Examples:
      eavy retract a1b2c3 :person/study Biology   # one specific fact
      eavy retract a1b2c3 :person/study           # all values of that attribute
      eavy retract a1b2c3                         # all facts of that entity

    Refs resolve by alias too:
      eavy retract a1b2c3 :person/fan-of person-ada
    """,
    "schema": """
    Schemas are entities that hold :db/* facts.

      eavy new :db/attr :person/name :db/type :type/str \\
        :db/cardinality :cardinality/one :db/doc "Full name"

    Schema attributes:
      :db/attr         the attribute keyword this entity defines
      :db/type         the value type (see below)
      :db/cardinality  :cardinality/one | :cardinality/many
      :db/doc          a documentation string

    Types & validation (a value that does not match is rejected):
      :type/str         any string
      :type/int         integer (booleans are not ints)
      :type/float       int or float (booleans excluded)
      :type/bool        true / false
      :type/ref         an entity id (eid prefix, full eid, UUID, or alias)
      :type/timestamp   ISO 8601 datetime string (a trailing "Z" is ok)
      :type/date        ISO 8601 date string (e.g. "2026-12-28")
      :type/uuid        UUID string
      :type/uri         URI string with a scheme (e.g. "https://example.com")

    Refs:
      For :type/ref the value is stored as an entity id (a reversed Crockford
      string); give an eid prefix, full eid, UUID, or alias. The dict form is
      not allowed.

    Cardinality:
      :cardinality/one    a single value; putting a new value retracts the old
      :cardinality/many   multiple values allowed
      (no :db/cardinality set -> no constraint; values accumulate like "many")
    """,
    "advanced": """
    Advanced: JSON output, redirection, subsets and snapshots.

    eavy writes machine-readable JSONL with --json (full values, including
    tx). Redirect it to build a new database from the active facts (schema,
    idents and data included):

      eavy --json match > fresh.jsonl
      eavy -d fresh.jsonl match          # read from the new file

    Build a subset by filtering before redirecting:

      eavy --json match :person/name > names.jsonl
      eavy --json match -e a1b2c3,d4e5f6 > two-entities.jsonl

    Materialise a snapshot as of a time with --as-of (ISO 8601):

      eavy --json match --as-of 2026-12-31T12:00:00Z > snapshot.jsonl
      eavy get a1b2c3 --as-of 2026-12-31T12:00:00Z   # view without redirecting

    Note: global flags such as --json go before the subcommand
    (e.g. `eavy --json match`, not `eavy match --json`).
    """,
}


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
