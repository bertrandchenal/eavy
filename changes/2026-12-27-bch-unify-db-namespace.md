---
title: "Unify built-in namespace under :db/"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# Unify built-in namespace under `:db/`

## Goal

Drop the dual built-in namespace (`:schema/` + `:db/`). All schema-meta
attributes now live under `:db/`, so the only built-in namespace is `:db/`.

## Mapping

| Before          | After           |
| :---            | :---            |
| `:schema/attr`  | `:db/attr`      |
| `:schema/type`  | `:db/type`      |
| `:schema/cardinality` | `:db/cardinality` |
| `:schema/doc`   | `:db/doc`       |
| `:db/ident`     | `:db/ident` (unchanged) |

`BUILTIN_NAMESPACES` is now just `(":db/",)`. Internal Python names
(`schema_eid`, `schema_defs`, `get_schema`, ...) are unchanged — only the
keyword namespace moved.

## Decision: code only, data untouched

The two existing `.eavy/*.jsonl` stores still use `:schema/*`, so schema
lookups against them return nothing and their attributes now error with
"has no schema". Data files and README were deliberately left unchanged;
they need a manual migration (rewrite `:schema/` → `:db/`) before use.

## Implementation

- [x] Rename `SCHEMA_TYPE` / `SCHEMA_CARDINALITY` / `SCHEMA_DOC` / `SCHEMA_ATTR`
      constants to the `:db/*` forms.
- [x] `BUILTIN_NAMESPACES` → `(":db/",)`; update `is_builtin_attr` docstring.
- [x] Update the "no schema" error message to reference `:db/attr` / `:db/type`.
- [x] Smoke-tested on a fresh DB: schema via `:db/` attrs, type enforcement,
      and missing-schema error all behave correctly.
- [ ] TODO: migrate `.eavy/store.jsonl` and `.eavy/famous-person.jsonl`.
- [x] Update README.md examples, output, and built-in-attribute docs to `:db/*`.
