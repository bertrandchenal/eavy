---
title: Graph walk (traverse :type/ref edges)
status: draft
author: bch
agent: maki
branch: main
updated: 2026-12-22
---

# Graph walk

## Intent

Add an `eavy walk` command that traverses `:type/ref` edges starting from an
entity. Given an entity and a ref attribute, follow the reference(s) to the
target entity(ies), optionally recursively, so users can explore the entity
graph.

## Decisions & Constraints

- **Depends on refs:** builds on the Datomic-style refs draft
  (`bch-2026-12-22-datomic-refs.md`); requires ref resolution (keyword ident
  or entity ID → target entity) to be implemented first.
- **Single-hop by default:** `eavy walk <eid> <ref-attr>` follows the ref
  attribute once and prints the target entity(ies).
- **Optional recursion:** a `--depth N` flag to follow edges transitively up to
  N hops.
- **Ref-only:** only attributes typed `:type/ref` are traversed; other
  attributes are rejected with a clear error.

## Usage

```bash
eavy walk 1 :person/knows            # single hop
eavy walk 1 :person/knows --depth 3  # traverse up to 3 hops
```

## Code Changes

1. **Ref resolution** — resolve a ref value (keyword ident or entity ID) to a
   target entity ID, reusing the refs draft logic.
2. **`cmd_walk`** — load active records, resolve the starting entity, follow
   the given `:type/ref` attribute, and print the reached entities (single hop
   or up to `--depth` hops).
3. **Parser** — add a `walk` subcommand with `entity`, `attr` (must be a
   `:type/ref` attribute), and optional `--depth`.

## Verification

1. With `:person/knows` refs set up (see refs draft), `eavy walk 1 :person/knows`
   prints the entity(ies) that entity `1` knows.
2. `eavy walk 1 :person/name` (a non-ref attribute) is rejected with a clear error.
3. With a chain `1 → 2 → 3`, `eavy walk 1 :person/knows --depth 2` prints
   entities `2` and `3`.
