---
title: "CLI: get accepts multiple eids; query renamed to find"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# CLI: `get` multiple eids; `query` → `find`

## Goal

Reduce the overlap between `get` and `query` and remove the `?`
placeholders.

## Changes

- **`get` accepts multiple entity ids** — space-separated positionals
  (`eavy get 1 2 3`). Ident aliases still resolve. Collects all positionals
  into a single `args` list (no `:attr` filter on `get`).
- **`query` renamed to `find`** — `find [attr]` takes `attr` as the optional
  positional; entity and value are flags: `--entity`/`-e` (comma-separated
  for multiple) and `--value`/`-v`. No `?` wildcards; omitted filter = no
  filter. All filters are ANDed.
- Removed `query_attr_type` (the `?` wildcard helper) and the old
  positional `entity`/`value` args.

## Notes

- `--value` uses the short alias `-v` (the request wrote `--v`; switch if
  that was intended).
- `find --value` compares via `serialize()` (type-sensitive), consistent
  with the `validate_triplet` fix.
- README.md updated to `get`/`find`.
