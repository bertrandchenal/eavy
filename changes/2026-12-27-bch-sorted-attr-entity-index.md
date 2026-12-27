---
title: "Sorted (attr, ent) index on Store"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# Sorted (attr, ent) index on `Store`

## Goal

Add `Store.index`, a single sorted list of `(attr, entity_id)` tuples, so that
"all entities having attribute X" and "all attrs under a namespace prefix"
(":schema/", ":user/", …) are O(log n + k) `bisect` lookups instead of a scan
of every `(ent, attr)` key in `Store.active`.

## Related invariant: entity ids are `int`

Entity ids are `int` end-to-end: the parser declares `type=int` for the
entity argument of `put` / `retract` / `get`, log records store `"e"` as an
int, `Store.active` is keyed by `(int, str)` and `next_id()` returns `int`.
`query` keeps a string entity argument because of the `?` wildcard and
resolves it through `Store.resolve()`, which returns an `int` and raises
`ValueError` for unknown non-numeric tokens (no pass-through). `put` /
`retract` / `get` therefore no longer accept `:db/ident` aliases; `query`
still does. Hand-edited logs with string `e` values are not coerced and are
out of scope.

Every `ent` in `Store.index` is an `int`.

## Decisions

1. **Shape:** one flat sorted `list[tuple[str, int]]`, not a dict of lists.
   Namespaced attr keywords make every prefix (":schema/") contiguous, so one
   structure serves both lookup kinds. The `int` entity component gives
   numeric ordering for free.
2. **Maintenance:** derived, rebuilt from `active` in the second pass of
   `Store.read()`. `active` stays the single source of truth; no drift on
   `append_batch` incremental reads or `as_of` replays.
3. **Construction:** build a `set` then `.sort()` — not `insort()`. `insort`
   is O(n) per insert (O(n²) over a growing log); one sort is O(n log n), and
   the set dedupes the `:cardinality/many` case (several values per
   `(ent, attr)`) for free.
4. **Scope:** `schema_map` and `schema_attr_map` were removed. Schema entity
   lookup goes through the index (`schema_eid()` loops
   `entities_for(":schema/attr")` and matches the fact value — fine for a
   small number of schema entries), and schema defs are derived from `active`
   (`schema_defs()`). Only `ident_map` remains as a derived map, for
   `:db/ident` alias resolution in `query`.
5. **Entity ids are `int` in records, `Store.active` and the index.** The
   index stores `rec["e"]` directly — no conversion. `resolve()` still maps
   `:db/ident` aliases to their numeric id (used by `query`).

## Implementation

- [x] 1. **Entity-token invariant / int ids** — parser `type=int` for
  `put` / `retract` / `get`; `Store.active` keyed by `(int, str)`;
  `next_id()` → `int`; `resolve()` → `int` or `ValueError`; `emit_facts` /
  `fact_group_order` simplified (the `isdigit()` special-case is gone).
  - Resolved: `:schema/*` and `:db/*` are built-in namespaces, writable
    without a schema (`is_builtin_attr()`), so `:db/ident` aliases can be
    asserted directly with `put`. A schema defined for a built-in attr is
    still enforced.
- [x] 2. **`Store.__init__`** — `self.index: list[tuple[str, int]] = []  # sorted (attr, ent) pairs`.
- [x] 3. **`Store.read()`** — materialize `active_recs` once and use it for
  both the schema pass and the index build;
  `self.index = sorted({(rec["a"], rec["e"]) for rec in active_recs})`.
  No separate reset is needed: the index is assigned fresh on every `read()`.
- [x] 4. **Lookup helper** — `entities_for(attr) -> list[int]`
  (`bisect_left`/`bisect_right` on `(attr, -1)` / `(attr, inf)`).
  (`attrs_with_prefix()` was implemented and then removed as unused.)
- [x] 5. **Schema maps removed** — `schema_attr_map` and `schema_map` deleted;
  new `schema_eid(attr)` (index loop) and `schema_defs(eid)` (derived from
  `active`); `get_schema()` = `schema_eid()` + `schema_defs()`;
  `cmd_schema_show` iterates `entities_for(":schema/attr")`.
- [x] 6. **Ordering** — plain tuple order is numeric because entity ids are
  `int`, so plain `bisect` stays consistent with the stored order. Do not
  sort the stored list with any other key, or `bisect` will silently break.
- [x] 7. **`cmd_query`** — when `e_pat == "?"` and `a_pat` is a concrete
  attribute, candidates come from `entities_for(a_pat)` plus
  `store.active.get((eid, a_pat))`; the `?`/`?` and specific-entity cases
  still scan `get_active()`.
- [x] 8. **Untouched** — `ident_map`, `_apply_active`, `get_active`
  (`emit_facts` / `fact_group_order` were simplified under step 1).

## Verification

No test suite exists in the repo; verified manually on 2026-12-27 against a
temp db (all passed):

```bash
export EAVY_DB=/tmp/eavy-idx-test.jsonl; rm -f "$EAVY_DB"
eavy schema set :user/name --type :type/str --cardinality :cardinality/one
eavy schema set :user/age --type :type/int
eavy new :user/name '"Ada"' :user/age 36
eavy new :user/name '"Grace"' :user/age 85
eavy query '?' :user/name      # both entities, via the index
eavy get 1 --json              # unchanged behaviour
eavy retract 1 :user/name      # entity 1 must disappear from :user/name
eavy query '?' :user/name      # only entity 2
eavy schema show               # schema maps unaffected

# entity-token invariant
eavy put user:ada :user/name '"Ada"'   # must fail: invalid int value (exit 2)
eavy put 42 :user/name '"Answer"'      # must succeed
```

Also checked: `query '?' :user/age --as-of 1` honours `as_of` (the child store
rebuilds the index through `read()`), a `:cardinality/many` entity appears
once in `entities_for()` while `query` returns all its values, `query
user:ada` resolves an alias, and `query nope` fails with `unknown entity`.

## Non-goals

- Removing `ident_map` (the last derived map) — `resolve()` still uses it for
  `query` aliases.
- Tolerating non-numeric `e` values in hand-edited logs.
- HTMX/UI work — the index simply makes a future "entities with attr X" view
  cheap.
