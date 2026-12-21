# eavy

`eavy` is a Python-based EAV (Entity-Attribute-Value) store
implementing a Datomic-style append-only transaction log. It provides
a flexible, schema-aware database where data is stored as immutable
triplets of entity, attribute, and value.

## Core Concepts

- **Append-only Log**: Every change is recorded as a new transaction
  in a JSONL file.
- **Entity Resolution**: Entities are identified by numeric IDs, but
  can be aliased using `:db/ident` (e.g., `person:ada`).
- **Strict Syntax**: All attributes must follow the `:namespace/name`
  format.
- **Schema Enforcement**: Supports type checking and cardinality
  constraints to ensure data integrity.

## Installation

```bash
pip install .
```

## Usage

### 1. Schema Management
Define the "rules" for your attributes.

#### Set Schema
Define a type and cardinality for an attribute.
```bash
# Usage: eavy schema set <attr> [--type <type>] [--cardinality <cardinality>] [--doc <text>]
eavy schema set :person/name --type :type/str --cardinality :cardinality/one --doc "Full name of the person"
```

#### Show Schema
View the definition of an attribute.
```bash
# Usage: eavy schema show <attr> [--as-of <tx_id>]
eavy schema show :person/name
```

### 2. Data Manipulation

#### New Entity
Allocate a new numeric ID and assert initial facts.
```bash
# Usage: eavy new <kind> [--ident <alias>] [--attr <attr> <val> ... ]
eavy new person --ident person:ada --attr :person/name "Ada Lovelace"
```

#### Put (Assert)
Add or update a triplet. If the attribute is `:cardinality/one`, the previous value is automatically retracted.
```bash
# Usage: eavy put <entity> <attr> <value>
eavy put 1 :person/name "Augusta Ada Lovelace"
```

#### Retract
Remove a specific value for an attribute.
```bash
# Usage: eavy retract <entity> <attr> <value>
eavy retract 1 :person/name "Augusta Ada Lovelace"
```

### 3. Querying

#### Get
Retrieve all active values for an entity, optionally filtered by attribute.
```bash
# Usage: eavy get <entity> [attr] [--as-of <tx_id>]
eavy get 1 :person/name
```

#### Query
Match active triplets using `?` as a wildcard.
```bash
# Usage: eavy query <entity> <attr> [value] [--as-of <tx_id>]
eavy query ? :person/name ?
```

## Options
- `-d, --db`: Path to the store file (default: `./.eavy/store.jsonl`).
- `--json`: Output results in machine-readable JSONL format.
- `-V, --version`: Show version.
