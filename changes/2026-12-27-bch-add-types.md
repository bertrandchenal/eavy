---
title: "Add timestamp, date, uuid, uri types"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# Add `timestamp`, `date`, `uuid`, `uri` types

## Goal

Extend the schema type system in `check_type` with four new types:
`:type/timestamp`, `:type/date`, `:type/uuid`, `:type/uri`.

## Types & validation

All four operate on `str` values (JSON strings):

- **`:type/timestamp`** — ISO 8601 datetime string. Validate via
  `datetime.fromisoformat()` (Python 3.14 handles full ISO 8601, incl. `Z`).
- **`:type/date`** — ISO 8601 date string (e.g. `"2026-12-27"`). Validate via
  `datetime.date.fromisoformat()`.
- **`:type/uuid`** — UUID string. Validate via `uuid.UUID(value)`.
- **`:type/uri`** — URI string with a scheme (e.g. `"https://example.com"`).
  Validate via `urllib.parse.urlparse` (require a scheme).

## Ref behavior change

`:type/ref` now **resolves values to entity IDs on write** (Datomic-style).
A ref value is an int (entity ID) or an alias string — nothing else (no dict
form). `put 3 :person/fan-of ada` now stores `fan-of=4` (the resolved eid), not
`fan-of="ada"`.

- Added `Store.resolve_ref(attr, value)`; called in `cmd_put`, `cmd_new`, and
  `cmd_retract` (so refs can be retracted by alias).
- `check_type`'s `:type/ref` now accepts `int` (entity IDs); resolution happens
  before validation.
- Unknown idents / invalid ref values raise `ValueError` (exit 2).

## Notes

- Requires imports: `datetime` (+ `date`), `uuid`, `urllib.parse`.
- `:type/number` and `:type/decimal` were considered but deferred.

## Implementation

- [x] Add `is_timestamp`, `is_date`, `is_uuid`, `is_uri` helper functions
      (str check + parse via try/except ValueError).
- [x] Register the four types in the `checks` dict in `check_type`.
- [x] Add imports: `uuid`, `urllib.parse`, `date`.
- [x] Tested: valid values for each type accepted (incl. `Z` timestamp);
      invalid and non-string values rejected (exit 2).
