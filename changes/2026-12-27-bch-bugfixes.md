---
title: "Bugfix series"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# Bugfix series

A series of bugfixes, tracked here until each warrants its own change file.

## Bugfixes

All five fixes are implemented in `eavy/cli.py` and verified by manual
smoke/regression tests (duplicates, no-op put, alias put/retract,
cardinality/one enforcement, type-sensitive retract, `as_of`, reload).

- [x] **Duplicate values on `new` / `put`** — `Store._apply_active` now skips
      appending a `+` record when an equivalent value (per `same_val`) is
      already active for the key; `cmd_put` returns early as a no-op when the
      exact value is already present (no redundant log record).

- [x] **`Store.read()` rebuilds indexes on every write** — `index` and
      `ident_map` are now maintained incrementally in `_apply_active` /
      `_apply_ident` (via `insort` / dict updates) instead of being rebuilt
      from scratch in `read()` on every write.

- [x] **`cmd_put` / `cmd_retract` no longer accept `:db/ident` aliases** —
      `put` and `retract` now parse `entity` as `str` and resolve it via
      `store.resolve()`, matching `get` / `query`. (`changes/2026-12-27-bch-misc.md`
      still claims `type=int` for `put`/`retract`/`get` and should be corrected.)

- [x] **`cmd_new` lets you violate `:cardinality/one` within the same
      command** — `cmd_new` now tracks seen attributes and errors when the
      same attribute is asserted with different values under
      `:cardinality/one`; exact duplicates are skipped.

- [x] **`validate_triplet` uses `!=` instead of `same_val`** — cardinality
      retraction now compares via `serialize(current_val) != serialize(value)`,
      so `1` vs `true` is treated as different, consistent with
      `_apply_active` and `cmd_retract`.
