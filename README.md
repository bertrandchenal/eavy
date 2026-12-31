# eavy

`eavy` is a Python-based EAV (Entity-Attribute-Value) store
implementing a Datomic-style append-only transaction log. It provides
a flexible, schema-aware database where data is stored as immutable
triplets of entity, attribute, and value.

## Core Concepts

- **Append-only Log**: Every change is recorded as a new transaction
  in a JSONL file.
- **Entity IDs**: Entities are identified by UUIDv7 ids, encoded as
  Crockford Base32 strings. Human output shows a 6-char prefix; `--json`
  shows full values (including `tx`).
- **`:db/ident` aliases** can be resolved with `get`/`match`
  (e.g. `eavy get ada`).
- **Strict Syntax**: All attributes must follow the `:namespace/name`
  format.
- **Built-in Attributes**: `:db/*` is writable without a schema. Every
  other attribute must have a schema before writing.
- **Schema Enforcement**: Supports type checking and cardinality
  constraints. Schema is just data, stored as `:db/attr`, `:db/type`,
  `:db/cardinality` and `:db/doc` facts.

## Installation

```bash
pip install .
```

## Usage

Define schema

``` shell
$ eavy new :db/attr :person/name :db/type :type/str :db/cardinality :cardinality/one :db/doc "Full name"
id=a1b2c3
$ eavy new :db/attr :person/study :db/type :type/str :db/doc "Field of study"
id=d4e5f6

$ eavy match
a1b2c3:db/
  attr=":person/name"
  cardinality=":cardinality/one"
  doc="Full name"
  type=":type/str"
d4e5f6:db/
  attr=":person/study"
  doc="Field of study"
  type=":type/str"
```

Add first record

``` shell
$ eavy new :person/name "Rosalind Franklin" :person/study Biolog :person/study Chemistry
id=g7h8j9

$ eavy get g7h8j9
g7h8j9:person/
  name="Rosalind Franklin"
  study="Biolog"
  study="Chemistry"
```

Fix it

``` shell
$ eavy retract g7h8j9 :person/study Biolog
- g7h8j9 :person/study "Biolog"

$ eavy get g7h8j9
g7h8j9:person/
  name="Rosalind Franklin"
  study="Chemistry"

$ eavy put g7h8j9 :person/study Biology
+ g7h8j9 :person/study "Biology"
```

Add second one

``` shell
$ eavy new :person/name "Ada Lovelace" :person/study Programming
id=m1n2p3
```

Add an alias

``` shell
$ eavy put m1n2p3 :db/ident ada
+ m1n2p3 :db/ident "ada"

$ eavy get ada
m1n2p3:db/
  ident="ada"
m1n2p3:person/
  name="Ada Lovelace"
  study="Programming"
```

List all records

``` shell
$ eavy match
a1b2c3:db/
  attr=":person/name"
  cardinality=":cardinality/one"
  doc="Full name"
  type=":type/str"
d4e5f6:db/
  attr=":person/study"
  doc="Field of study"
  type=":type/str"
m1n2p3:db/
  ident="ada"
g7h8j9:person/
  name="Rosalind Franklin"
  study="Chemistry"
  study="Biology"
m1n2p3:person/
  name="Ada Lovelace"
  study="Programming"
```

Find by entity

``` shell
$ eavy get g7h8j9
g7h8j9:person/
  name="Rosalind Franklin"
  study="Chemistry"
  study="Biology"
```

or

``` shell
$ eavy match --entity g7h8j9
g7h8j9:person/
  name="Rosalind Franklin"
  study="Chemistry"
  study="Biology"
```

Find by attr

``` shell
$ eavy match :person/study
g7h8j9:person/
  study="Chemistry"
  study="Biology"
m1n2p3:person/
  study="Programming"
```


or by value

``` shell
$ eavy match --value Programming
m1n2p3:person/
  study="Programming"
```


## Options
- `-d, --db`: Path to the store file (default: `./.eavy/store.jsonl`, or `EAVY_DB`).
- `--json`: Output results in machine-readable JSONL format (full values, including `tx`).
- `--compact`: Compact single-line output.
- `-V, --version`: Show version.

Note: entity ids are UUIDv7 encoded as Crockford Base32. Human output
shows a 6-char prefix; `--json` shows full values. `--as-of` takes an
ISO 8601 timestamp. `get` reads ids from stdin when no arguments are
given, and `match -l` prints matching id prefixes for piping to `get`.
