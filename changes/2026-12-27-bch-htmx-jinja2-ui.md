---
title: "HTMX + Jinja2 UI"
status: draft
author: bch
agent: maki
branch: main
updated: 2026-12-27
---

# HTMX + Jinja2 UI

A clean HTMX + Jinja2 UI for `eavy` works best with **one thin shell
(`base.html`)** and **small, composable partials** that match your
`/n/{db}/...` API (mandatory `.html` suffix) and `as_of` time-travel
model:

- [ ] One thin shell template (`base.html`)
- [ ] Composable partials matching the `/n/{db}/...` API
- [ ] `as_of` scrubber wired through every partial
- [ ] Write responses trigger a transaction-stream refresh (`HX-Trigger`)

* **`_entity_card.html`** — Shows the entity's `:db/ident` alias (if
  any), groups active attributes by namespace (entities have no
  `:entity/kind`), links `:type/ref` values, and includes a `<details>`
  raw JSONL fallback.
* **`_put_form.html`** — Adapts its input control from `:schema/type`
  and `:schema/cardinality` (replace-in-place for `:cardinality/one`,
  add-chip for `:cardinality/many`), and swaps the target entity
  card + tx stream on submit. Only schema-defined attributes are
  offered; unknown attributes are rejected with `400`.
* **`_tx_stream.html`** — Renders the append-only log as a `tx` diff
  feed (`+` assertions, `-` retractions, `t` timestamps) with an
  `as_of` scrubber.

## File Layout

```text
templates/
  base.html
  partials/
    _entity_card.html
    _put_form.html
    _tx_stream.html
```

## 1. `base.html` (Shell + `as_of` Scrubber)

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>eavy · {{ db }}</title>
  <script src="https://unpkg.com/htmx.org@2.0.4"></script>
  <style>
    :root { --bg: #0f1115; --panel: #171a21; --line: #2a303c; --text: #e6e9ef; --muted: #9aa3b2; --add: #2ea043; --del: #f85149; }
    body { margin: 0; font: 14px/1.5 ui-sans-serif, system-ui, sans-serif; background: var(--bg); color: var(--text); }
    header { display: flex; gap: 1rem; align-items: center; padding: .75rem 1.25rem; border-bottom: 1px solid var(--line); background: var(--panel); }
    main { display: grid; grid-template-columns: 1.2fr 1fr; gap: 1rem; padding: 1.25rem; max-width: 1280px; margin: 0 auto; }
    .card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 1rem; }
    .meta { display: flex; gap: .5rem; align-items: center; flex-wrap: wrap; margin-bottom: .75rem; }
    .badge { font-family: ui-monospace, monospace; font-size: 12px; padding: .15rem .5rem; border-radius: 999px; border: 1px solid var(--line); color: var(--muted); }
    table { width: 100%; border-collapse: collapse; }
    th, td { text-align: left; padding: .4rem .5rem; border-bottom: 1px solid var(--line); vertical-align: top; }
    .mono { font-family: ui-monospace, monospace; font-size: 12.5px; }
    .op-add { color: var(--add); font-weight: 700; }
    .op-del { color: var(--del); font-weight: 700; text-decoration: line-through; }
    .tx-hdr { font-size: 12px; color: var(--muted); margin-top: .75rem; border-top: 1px dashed var(--line); padding-top: .4rem; }
    .form-row { display: grid; gap: .5rem; margin-bottom: .65rem; }
    input, select, button { font: inherit; padding: .45rem .6rem; border-radius: 6px; border: 1px solid var(--line); background: var(--bg); color: var(--text); }
    button { cursor: pointer; font-weight: 600; }
    .err { color: var(--del); font-size: 13px; margin-top: .4rem; }
    @media (max-width: 900px) { main { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <header>
    <strong>eavy</strong>
    <span class="badge">{{ db }}</span>
    <form hx-get="/n/{{ db }}/entities/{{ entity_id }}.html" hx-target="#workspace" hx-push-url="true" style="margin-left:auto;display:flex;gap:.5rem;align-items:center;">
      <label class="badge" for="as_of">as_of tx</label>
      <input id="as_of" name="as_of" type="number" min="1" value="{{ as_of or '' }}" placeholder="HEAD" style="width:6rem;">
      <button type="submit">Apply</button>
    </form>
  </header>

  <main id="workspace">
    <section style="display:grid;gap:1rem;align-content:start;">
      <div id="entity-card">{% include "partials/_entity_card.html" %}</div>
      <div id="put-form">{% include "partials/_put_form.html" %}</div>
    </section>
    <aside class="card">
      <div id="tx-stream"
           hx-get="/n/{{ db }}/log.html?entity={{ entity_id }}{% if as_of %}&as_of={{ as_of }}{% endif %}"
           hx-trigger="eavy:tx from:body">
        {% include "partials/_tx_stream.html" %}
      </div>
    </aside>
  </main>
</body>
</html>
```

## 2. `partials/_entity_card.html` (Entity Card)

Expects `entity_id`, `ident` (optional `:db/ident` alias),
`grouped_attrs` (`dict[str, list[dict]]` keyed by namespace, each item
having `a`, `v`, `tx`, `type`, `doc`), and `raw_records`. Grouping by
namespace replaces the removed `:entity/kind` pin.

```html
<article class="card">
  <div class="meta">
    <h2 style="margin:0;font-size:1.1rem;">Entity <span class="mono">#{{ entity_id }}</span></h2>
    {% if ident %}<span class="badge">ident: {{ ident }}</span>{% endif %}
    {% if as_of %}<span class="badge">@ tx {{ as_of }}</span>{% endif %}
  </div>

  {% for ns, rows in grouped_attrs.items() %}
    <h3 style="margin:.8rem 0 .35rem;font-size:.85rem;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;">
      {{ ns }}
    </h3>
    <table>
      <tbody>
        {% for row in rows %}
          <tr>
            <td class="mono" style="width:34%;">
              {{ row.a }}
            </td>
            <td class="mono">
              {% if row.type == ":type/ref" %}
                {% set ref_id = row.v.ref if row.v is mapping else row.v %}
                <a href="/n/{{ db }}/entities/{{ ref_id }}.html"
                   hx-get="/n/{{ db }}/entities/{{ ref_id }}.html{% if as_of %}?as_of={{ as_of }}{% endif %}"
                   hx-target="#workspace"
                   hx-push-url="true">{{ ref_id }}</a>
              {% elif row.type == ":type/bool" %}
                {{ "true" if row.v else "false" }}
              {% else %}
                {{ row.v }}
              {% endif %}
              {% if row.doc %}<div style="color:var(--muted);font-family:sans-serif;font-size:12px;">{{ row.doc }}</div>{% endif %}
            </td>
            <td class="mono" style="width:5rem;color:var(--muted);text-align:right;">tx {{ row.tx }}</td>
          </tr>
        {% endfor %}
      </tbody>
    </table>
  {% else %}
    <p style="color:var(--muted);">No active facts for this entity.</p>
  {% endfor %}

  <details style="margin-top:.9rem;">
    <summary class="mono" style="cursor:pointer;color:var(--muted);">Raw JSONL records ({{ raw_records|length }})</summary>
    <pre class="mono" style="overflow:auto;max-height:220px;margin:.5rem 0 0;">{% for r in raw_records %}{{ r | tojson }}
{% endfor %}</pre>
  </details>
</article>
```

## 3. `partials/_put_form.html` (Schema-Driven Put Form)

Expects `schema_attrs` (list of `{attr, type, cardinality, doc}`, built
from the entities carrying a `:schema/attr` fact — see
`Store.entities_for(":schema/attr")` / `Store.schema_defs()`), defaulting to
the selected `attr` (or first available). Uses `hx-swap="outerHTML"` on error
(`400`) so validation messages stay inline without mutating the log.
Attributes without a schema are not listed: writes to them are rejected
(`400`).

```html
{% set selected = schema_attrs | selectattr("attr", "equalto", selected_attr) | first | default(schema_attrs[0] if schema_attrs else none) %}
{% set vtype = selected.type if selected else None %}
{% set card = selected.cardinality if selected else ":cardinality/many" %}

<form class="card"
      hx-post="/n/{{ db }}/facts.html"
      hx-target="#entity-card"
      hx-swap="innerHTML">
  <input type="hidden" name="entity" value="{{ entity_id }}">
  {% if as_of %}<input type="hidden" name="as_of" value="{{ as_of }}">{% endif %}
  <div class="meta">
    <strong>Assert Fact</strong>
    <span class="badge">{{ card }}</span>
  </div>

  <div class="form-row">
    <label class="mono" for="attr-select">Attribute</label>
    <select id="attr-select"
            name="attr"
            hx-get="/n/{{ db }}/entities/{{ entity_id }}/put-form.html"
            hx-target="#put-form"
            hx-swap="innerHTML"
            hx-include="closest form">
      {% for s in schema_attrs %}
        <option value="{{ s.attr }}" {% if selected and s.attr == selected.attr %}selected{% endif %}>
          {{ s.attr }}{% if s.type %} ({{ s.type }}){% endif %}
        </option>
      {% endfor %}
    </select>
  </div>

  <div class="form-row">
    <label class="mono" for="val-input">
      Value {% if card == ":cardinality/one" %}(replaces active){% else %}(adds assertion){% endif %}
    </label>
    {% if vtype == ":type/bool" %}
      <select id="val-input" name="value">
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    {% elif vtype == ":type/int" %}
      <input id="val-input" name="value" type="number" step="1" required>
    {% elif vtype == ":type/float" %}
      <input id="val-input" name="value" type="number" step="any" required>
    {% else %}
      <input id="val-input" name="value" type="text" placeholder='e.g. "Ada Lovelace" or JSON literal' required>
    {% endif %}
    {% if selected and selected.doc %}
      <small style="color:var(--muted);">{{ selected.doc }}</small>
    {% endif %}
  </div>

  <button type="submit">
    {{ "Replace value" if card == ":cardinality/one" else "Assert value" }}
  </button>

  {% if error %}
    <div class="err" role="alert">{{ error }}</div>
  {% endif %}
</form>
```

## 4. `partials/_tx_stream.html` (Tx Diff Stream)

Expects `tx_groups` (list of `{tx, t, entries}` ordered newest-first
or oldest-first, where each entry has `op`, `e`, `a`, `v`).

```html
<div class="meta" style="justify-content:space-between;">
  <strong>Transaction Stream</strong>
  <span class="badge">{{ tx_groups|length }} tx</span>
</div>

{% for grp in tx_groups %}
  <div class="tx-hdr mono">
    tx #{{ grp.tx }} {% if grp.t %}· {{ grp.t }}{% endif %}
  </div>
  {% for rec in grp.entries %}
    <div class="mono" style="padding:.2rem 0;">
      {% if rec.op == "+" %}
        <span class="op-add">+</span>
      {% else %}
        <span class="op-del">-</span>
      {% endif %}
      <span>e={{ rec.e }}</span>
      <span>{{ rec.a }}</span>
      <span class="{% if rec.op == '-' %}op-del{% endif %}">{{ rec.v | tojson }}</span>
    </div>
  {% endfor %}
{% else %}
  <p style="color:var(--muted);">No transactions in this window.</p>
{% endfor %}
```

## Wiring Notes for FastAPI + HTMX

* **Triggering the stream on writes:** On successful
  `POST /n/{db}/facts.html` (body `entity`, `attr`, `value`), return
  `HX-Trigger: eavy:tx` so the sidebar stream refreshes automatically
  without coupling the form to the log DOM.
* **Schema-less attributes:** writes to an attribute with no schema are
  rejected with `400` (mirrors `Store.validate_triplet`), except built-in
  `:schema/*` and `:db/*` attributes, which are writable without a schema.
  `_put_form.html` only lists schema-defined attributes — there is no
  free-text fallback.
* **Conflicts (pending):** return `409` with `_put_form.html` carrying
  `error` and `HX-Retarget: #put-form`, `HX-Reswap: innerHTML` on
  `:unique/value` or `:unique/identity` collisions. This depends on
  `changes/2026-12-22-bch-uniqueness-constraints.md`; `:schema/unique`
  is not in the schema vocabulary yet, so no `unique` badges are
  rendered.

## Decisions

- **Route shape:** the UI reuses the `/n/{db}/...` paths from
  `changes/2026-12-26-bch-web-api-endpoint.md` with the mandatory
  `.html` suffix. There is no separate `/ui` prefix.
- **Schema source:** attribute schemas come from entities carrying a
  `:schema/attr` fact, resolved through the index (`Store.entities_for()` /
  `Store.schema_eid()`) with definitions derived from `active`
  (`Store.schema_defs()`) — not from `:db/ident` aliases (commit `f81b58c`).
- **No entity kinds:** `:entity/kind` was removed, so the card groups
  attributes by namespace instead of pinning a kind.
- **`unique` is deferred:** `:schema/unique` has not landed yet, so
  `unique` badges and `409` handling are omitted from the partials.

## Open Questions

- **`.html` on entity read:** `GET /n/{db}/entities/{entity}.html`
  returns the full `base.html` page while `…/card.html` returns only
  the partial. Confirm that split, or make the entity read return the
  partial and add a separate page route.
