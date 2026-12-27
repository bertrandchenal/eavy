---
title: "Web API endpoint"
status: draft
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# Web API endpoint


## Endpoints

Every path requires a mandatory format suffix (shown inline): `.json`
(JSON) or `.html` (HTML); `/log` also accepts `.jsonl` (JSONL).

| Area | Verb | Path | Path / Query / Body Parameters | Resolves to |
| :--- | :--- | :--- | :--- | :--- |
| **Health & Meta** | `GET` | `/health{.json\|.html}` | none | Service status, `data_dir` |
| **Databases** | `GET` | `/i/dbs{.json\|.html}` | none | Available `dbname`s in `data_dir` |
| **Entities** | `POST` | `/n/{db}/entities{.json\|.html}` | Path: `db`. Body: `attrs?` (attr/value pairs), `start_id?` | `<data_dir>/<db>.jsonl` |
| **Entity Read** | `GET` | `/n/{db}/entities/{entity}{.json\|.html}` | Path: `db`, `entity`. Query: `attr?`, `as_of?` | `<data_dir>/<db>.jsonl` |
| **Assertions** | `POST` | `/n/{db}/facts{.json\|.html}` | Path: `db`. Body: `entity`, `attr`, `value` | `<data_dir>/<db>.jsonl` |
| **Retractions** | `POST` | `/n/{db}/facts/retract{.json\|.html}` | Path: `db`. Body: `entity`, `attr?`, `value?` | `<data_dir>/<db>.jsonl` |
| **Query** | `GET` | `/n/{db}/query{.json\|.html}` | Path: `db`. Query: `entity` (`?`), `attr` (`?`), `value?`, `as_of?` | `<data_dir>/<db>.jsonl` |
| **Schema List** | `GET` | `/n/{db}/schema{.json\|.html}` | Path: `db`. Query: `namespace?`, `as_of?` | `<data_dir>/<db>.jsonl` |
| **Schema Upsert** | `PUT` | `/n/{db}/schema/{namespace}/{name}{.json\|.html}` | Path: `db`, `namespace`, `name`. Body: `type?`, `cardinality?`, `doc?` | `<data_dir>/<db>.jsonl` |
| **Raw Log** | `GET` | `/n/{db}/log{.json\|.jsonl}` | Path: `db`. Query: `after_tx?`, `as_of?` | `<data_dir>/<db>.jsonl` |
| **UI: Entity page** | `GET` | `/n/{db}/entities/{entity}.html` | Path: `db`, `entity`. Query: `as_of?` | Full HTML page (`base.html`) |
| **UI: Entity card** | `GET` | `/n/{db}/entities/{entity}/card.html` | Path: `db`, `entity`. Query: `as_of?` | `_entity_card.html` partial |
| **UI: Put form** | `GET` | `/n/{db}/entities/{entity}/put-form.html` | Path: `db`, `entity`. Query: `as_of?` | `_put_form.html` partial |
| **UI: Tx stream** | `GET` | `/n/{db}/log.html` | Path: `db`. Query: `entity?`, `as_of?` | `_tx_stream.html` partial |

## Decisions

- **Response format = mandatory URL extension.** Every route URL ends in a
  reserved suffix — `.json` (JSON), `.html` (HTML), `.jsonl` (JSONL). The
  router strips exactly one trailing suffix to choose the format; there is
  **no default format**. Idents whose name already ends in a reserved suffix
  are addressed by doubling it (entity `user:profile.json` →
  `/n/db/entities/user:profile.json.json`). For `/log`, `.jsonl` returns
  JSONL and `.json` returns a JSON array; its `format` query param is
  dropped in favor of the extension.
- **Multi-database model**: the FastAPI app instantiates one `Store` per
  `<db>.jsonl` file in `data_dir` (instead of one global file path).
- **Value encoding in query strings**: follow the CLI `parse_value()`
  convention — try `json.loads`, fall back to the raw text.
- **`as_of` semantics**: keep the CLI logic — no `as_of` means latest, and
  the bound is inclusive (`rec["tx"] <= as_of`).
- **Write concurrency**: the app holds one write lock per `Store`; reads
  need no lock because the files are append-only.
- **Entity token resolution**: entity ids are `int` by invariant (see
  `changes/2026-12-27-bch-sorted-attr-entity-index.md`). The `put` / `retract`
  / `get` entity arguments are parsed as `int`, so they accept only numeric
  ids. `query` keeps a string `entity` parameter for the `?` wildcard and
  resolves it via `Store.resolve()`: a `:db/ident` alias resolves to its
  numeric id, a decimal string resolves to itself, anything else is rejected
  with `400` (CLI exit 2). The `?` wildcard is not used in path params. An
  alias that itself contains a reserved suffix still needs the doubling rule
  above.
- **Status codes**: `200` for reads and the idempotent schema `PUT`; empty
  collections return `200` with `[]` (not 404). `POST /entities` and
  `POST /facts` return `201`. An entity with no facts is treated as not
  found → `404` (mirrors CLI `cmd_get` exit 1); unknown db/resource also
  `404`. Validation errors → `400` (CLI exit 2). `409` is reserved for
  constraint conflicts (mostly unused until `unique` lands — see
  `changes/2026-12-22-bch-uniqueness-constraints.md`). Error bodies follow
  the requested format suffix (`.json` → JSON error, `.html` → HTML error
  page).
- **Retraction semantics** (aligned with the CLI): `POST /facts/retract`
  accepts `entity` with optional `attr` and `value`. Providing `value`
  retracts that fact; omitting `value` retracts all values for `attr`;
  omitting `attr`   retracts all facts of the entity.
- **Schema identity** (commit `f81b58c`): schema attributes are entities
  carrying a `:schema/attr` fact; they are no longer `:db/ident` aliases,
  and `:entity/kind` no longer exists. There is no `schema_map` /
  `schema_attr_map`: the schema entity for an attribute is found through the
  index (`Store.schema_eid()`, looping `entities_for(":schema/attr")`) and
  its definitions are derived from `active` (`Store.schema_defs()`).
  `:db/ident` remains only as an entity alias for `resolve()` (`query`).
- **Schema-less writes:** an attribute with no schema is rejected with
  `400` (`Store.validate_triplet`), matching `eavy put` / `eavy new`.
- **UI routes:** the `.html` rows above (`…/card.html`,
  `…/put-form.html`, `/log.html`) return partials for the HTMX UI in
  `changes/2026-12-27-bch-htmx-jinja2-ui.md`; `GET
  /n/{db}/entities/{entity}.html` returns the full page.

