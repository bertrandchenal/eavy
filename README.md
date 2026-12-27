# eavy

`eavy` is a Python-based EAV (Entity-Attribute-Value) store
implementing a Datomic-style append-only transaction log. It provides
a flexible, schema-aware database where data is stored as immutable
triplets of entity, attribute, and value.

## Core Concepts

- **Append-only Log**: Every change is recorded as a new transaction
  in a JSONL file.
- **Entity IDs**: Entities are identified by numeric IDs (`int`).
  `:db/ident` aliases can be resolved with `query`
  (e.g. `eavy query person-ada`).
- **Strict Syntax**: All attributes must follow the `:namespace/name`
  format.
- **Built-in Attributes**: `:schema/*` and `:db/*` are writable without
  a schema. Every other attribute must have a schema before writing.
- **Schema Enforcement**: Supports type checking and cardinality
  constraints. Schema is just data, stored as `:schema/attr`,
  `:schema/type`, `:schema/cardinality` and `:schema/doc` facts.


## Installation

```bash
pip install .
```

## Usage

Define schema

``` shell
$ eavy new :schema/attr :person/name :schema/type :type/str :schema/cardinality :cardinality/one :schema/doc "Full name"
tx=1 id=1
$ eavy new :schema/attr :person/study :schema/type :type/str :schema/doc "Field of study"
tx=2 id=2

$ eavy query
1:schema/
  attr=":person/name"
  cardinality=":cardinality/one"
  doc="Full name"
  type=":type/str"
2:schema/
  attr=":person/study"
  doc="Field of study"
  type=":type/str"
```

Add first record

``` shell
$ eavy new :person/name "Rosalind Franklin" :person/study Biolog :person/study Chemistry
tx=3 id=3

$ eavy get 3
3:person/
  name="Rosalind Franklin"
  study="Biolog"
  study="Chemistry"
```

Fix it

``` shell
$ eavy retract 3 :person/study Biolog
tx=4 - 3 :person/study "Biolog"

$ eavy get 3
3:person/
  name="Rosalind Franklin"
  study="Chemistry"

$ eavy put 3 :person/study  Biology
tx=5 + 3 :person/study "Biology"
```

Add second one

``` shell
$ eavy new :person/name "Ada Lovelace" :person/study Programming
tx=6 id=4
```

Add an alias

``` shell
$ eavy put 4 :db/ident ada
tx=7 + 4 :db/ident "ada"

$ eavy get ada
4:db/
  ident="ada"
4:person/
  name="Ada Lovelace"
  study="Programming"
```

List all records

``` shell
$ eavy query
4:db/
  ident="ada"
3:person/
  name="Rosalind Franklin"
  study="Chemistry"
  study="Biology"
4:person/
  name="Ada Lovelace"
  study="Programming"
1:schema/
  attr=":person/name"
  cardinality=":cardinality/one"
  doc="Full name"
  type=":type/str"
2:schema/
  attr=":person/study"
  doc="Field of study"
  type=":type/str"
```

Query by entity

``` shell
$ eavy get 3
3:person/
  name="Rosalind Franklin"
  study="Chemistry"
  study="Biology"
```

or

``` shell
$ eavy query 3
3:person/
  name="Rosalind Franklin"
  study="Chemistry"
  study="Biology"
```

Query by attr

``` shell
$ eavy query ? :person/study
3:person/
  study="Chemistry"
  study="Biology"
4:person/
  study="Programming"
```


or by value

``` shell
$ eavy query ? ? Programming
4:person/
  study="Programming"
```


## Options
- `-d, --db`: Path to the store file (default: `./.eavy/store.jsonl`, or `EAVY_DB`).
- `--json`: Output results in machine-readable JSONL format.
- `--compact`: Compact single-line output.
- `-V, --version`: Show version.
