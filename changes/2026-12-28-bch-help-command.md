---
title: "Add a `help` command with topics and show-and-tell examples"
status: implemented
author: bch
agent: maki
branch: main
updated: 2026-12-28
---

# Add a `help` command with topics

## Goal

Add a `help` subcommand that prints basic usage and concepts by default, and
accepts an optional topic to drill into specific areas (`help put`, `help get`,
`help schema`, `help advanced`, …). The help text is driven by **examples
(show-and-tell)** rather than dry reference material.

## Implementation approach

- A module-level `HELP_TOPICS` dict maps each topic to a dedented, triple-quoted
  string (`textwrap.dedent` + `.strip()` when printing).
- `cmd_help(store, args)` prints `HELP_TOPICS[args.topic or "overview"]`;
  unknown topics print the known topic list to stderr and exit 2. `store` is
  unused but kept to match the `(store, args)` handler signature used by
  `main()`.
- `help all` prints every topic in `HELP_ORDER`, joined by blank lines
  (`all` is handled specially, not stored in the dict).
- Wired a `help` subparser in `build_parser` with `topic` as `nargs="?"`.
  Coexists with argparse's own `-h`/`--help` (terse per-subcommand usage).
- Topics: `overview` (default), `put`, `get`, `find`, `new`, `retract`,
  `schema`, `advanced`, plus `all`.

## Content covered

- `overview` — what EAV is, attributes/namespaces, basic concepts (append-only
  log, schema-as-data, cardinality, idents), and the sub-topic list.
- Per-command topics for `put`, `get`, `find`, `new`, `retract` with examples.
- Guidelines: how `:db/ident` aliases resolve; how `put` respects
  `:cardinality/one` (auto-retracts the prior value; identical put is a no-op).
- `schema` — all types and what validation each does (`:type/str|int|float|
  bool|ref|timestamp|date|uuid|uri`) and how refs work (resolved to entity ids
  on write; int or alias string only).
- `advanced` — `--json` + redirection to build a new DB, filtering to build a
  subset, and materialising a snapshot with `--as-of`. Also notes that global
  flags like `--json` go before the subcommand.

## Example consistency (post-implementation remark)

The `put`/`get` examples were made mutually consistent into one story:
entity 3 = "Rosalind Franklin" (name + `study=Biology`), `person-ada` =
"Ada Lovelace". Changes:
- `put`: entity 3 gets name + `Biology`; alias example uses
  `person-ada :person/name "Ada Lovelace"`.
- `get`: sample output for entity 3 now shows `name="Rosalind Franklin"`
  and `study="Biology"` (previously showed `name="Ada"` on entity 3,
  which contradicted `put`).
- `find`: `-v "Ada Lovelace"` (was `-v Ada`, which would not match).
- `new`: example uses "Grace Hopper" to avoid duplicating Ada Lovelace.

## Verification

- All topics render; unknown topic exits 2.
- `help all` prints all topics in `HELP_ORDER` (overview → advanced).
- `advanced` flows validated against a temp DB: full `--json find` redirect
  replays identically; subset by attribute replays; `--as-of` snapshot replays;
  `--json` before subcommand works, after does not (documented).
- `help` works even with a nonexistent DB file; `eavy -h` still works.
- Smoke regression on put/get/find/new/retract unchanged.

## Implementation

- [x] Add `cmd_help` and wire a `help` subparser in `build_parser`.
- [x] Write the main-overview text (EAV, attributes/namespaces, basic concepts,
      sub-topic list).
- [x] Write per-command help text for `put`, `get`, `find`, `new`, `retract`.
- [x] Write `schema` topic help (types + validation + refs).
- [x] Write `advanced` topic help (`--json` redirection, subset, `--as-of`
      snapshot).
- [x] Include ident and cardinality guidelines in the relevant topics.
- [x] Smoke-test `help`, `help schema`, `help advanced`, `help put`.
- [x] Add `all` topic printing every topic.
- [x] Make `put`/`get` examples mutually consistent.
