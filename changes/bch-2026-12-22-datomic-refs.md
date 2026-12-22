---
title: Datomic-style refs (keyword idents + entity IDs, with existence checks)
status: draft
author: bch
agent: maki
branch: main
updated: 2026-12-22
---

# Datomic-style refs

## Intent

Support Datomic-style references in `eavy/cli.py`. A ref value is either an
**integer entity ID** or a **keyword ident** in `:namespace/name` form
(`:person/charles`). The `{"ref": ...}` wrapper form is dropped. Ref targets are
resolved via the `:db/ident` map at read/walk time, and writes validate that the
target entity exists — dangling refs are rejected.

## Decisions & Constraints

- **Two accepted ref forms:**
  - integer entity ID (exclude `bool`, which is a subclass of `int`)
  - string matching `:namespace/name` (keyword ident), reusing `ATTR_RE`
- **Drop the `{"ref": ...}` dict form** — too verbose for CLI use.
- **Existence check required:** a ref to a non-existent entity, or an ident that
  does not resolve, is rejected with a clear error and exit `2`.
- **Store-aware validation:** `check_type` is a pure function (no store access),
  so existence checks move into `validate_triplet` / a `resolve_ref` helper.
- **Migrate existing idents to Datomic keywords:** `person:ada` → `:person/ada`,
  `person:charles` → `:person/charles`. Entity 3's `:person/name` is already
  Datomic-style. (Note: the old `namespace:name` aliases stop resolving.)

## Code Changes

1. **`:type/ref` check** — accept `int` (not `bool`) or `str` matching `ATTR_RE`;
   remove the `{"ref": ...}` dict branch.
2. **`resolve_ref` helper** (store-aware) — given a ref value, return the target
   entity ID: `int` → itself; `str` keyword → look up the `:db/ident` map; raise
   on a missing target.
3. **`validate_triplet`** — for attributes typed `:type/ref`, call `resolve_ref`
   to enforce existence; reject dangling refs.
4. **Data migration** — rewrite the `:db/ident` values `person:ada` →
   `:person/ada` and `person:charles` → `:person/charles` (retract old, assert
   new in one `tx`).

## Usage

Declare the attribute as a ref, then assert refs by keyword or entity ID:

```bash
eavy schema set :person/knows --type :type/ref --cardinality :cardinality/many
eavy put 1 :person/knows :person/charles   # keyword ref (ident)
eavy put 1 :person/knows 2                 # entity-id ref
```

## Verification

1. `eavy put 1 :person/knows :person/charles` succeeds; value stored as
   `":person/charles"`.
2. `eavy put 1 :person/knows 2` succeeds; value stored as `2`.
3. `eavy put 1 :person/knows :person/nobody` fails with exit `2` (dangling
   ident).
4. `eavy put 1 :person/knows 999` fails with exit `2` (missing entity).
5. After migration, `eavy get :person/ada` resolves to entity `1`; the old
   `person:ada` alias no longer resolves.
