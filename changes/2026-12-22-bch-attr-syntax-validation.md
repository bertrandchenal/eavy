---
title: "Enforce :namespace/name attribute syntax on CLI arguments in eavy/cli.py"
status: done
author: bch
agent: maki
branch: main
updated: 2026-12-22
---

# Task: Enforce `:namespace/name` attribute syntax on CLI arguments in `eavy/cli.py`

## Intent
Validate attribute arguments at CLI parse time so malformed attributes (missing `:`, missing `/`, empty namespace/name, or invalid characters) fail fast with a clear `argparse` error before mutating or querying the store.

## Decisions & Constraints
- **Format:** `:<namespace>/<name>` where both `<namespace>` and `<name>` are non-empty identifiers (e.g., `:user/name`, `:db/ident`, `:mail/spam-score`).
- **Scope:** Apply to every CLI argument that accepts an attribute (`put`, `get` optional `attr`, `retract`, `query` unless it is the `"?"` wildcard, and `new --attr` `ATTR`).
- **Error reporting:** Raise `argparse.ArgumentTypeError` from a custom `argparse` type callback so `argparse` prints the error to `stderr` and exits with status `2` (consistent with existing `ValueError` handling).
- **No silent rewriting:** Do not auto-prepend `:` or coerce `user.name` into `:user/name`.

## Code Changes

### 1. Attribute parser & validator
Add `attr_type()` right next to `parse_value()`:

```python
import re

ATTR_RE = re.compile(r"^:[a-z0-9._-]+/[a-z0-9._-]+$")

def attr_type(raw: str) -> str:
    """Validate and return a namespaced keyword attribute in :namespace/name form."""
    if not ATTR_RE.fullmatch(raw):
        raise argparse.ArgumentTypeError(
            f"invalid attribute '{raw}': expected :namespace/name (e.g., :user/name)"
        )
    return raw


def query_attr_type(raw: str) -> str:
    """Allow '?' wildcard for query; otherwise enforce :namespace/name."""
    if raw == "?":
        return raw
    return attr_type(raw)

```

### 2. Wire `attr_type` / `query_attr_type` into `build_parser()`

Update the subcommand definitions so validation happens during argument parsing:

```python
    p_put.add_argument("attr", type=attr_type, help="attribute keyword (e.g., :user/name)")

    p_get.add_argument("attr", nargs="?", type=attr_type, help="optional attribute filter")

    p_retract.add_argument("attr", type=attr_type, help="attribute keyword")

    p_query.add_argument("attr", type=query_attr_type, help="attribute or '?'")

    p_new.add_argument(
        "--attr",
        nargs=2,
        action="append",
        default=[],
        metavar=("ATTR", "VALUE"),
        help="initial attribute/value pair (ATTR must be :namespace/name)",
    )

```

### 3. Validate `new --attr` pairs in `cmd_new`

Because `nargs=2` with `action="append"` passes a 2-tuple `(ATTR, VALUE)` rather than a single `type=` argument, validate `attr_type(attr)` inside `cmd_new` (and catch `argparse.ArgumentTypeError` in `main()` if needed, or raise `ValueError` / call `parser.error()`):

```python
    validated_attrs: list[tuple[str, Any]] = []
    for raw_attr, raw_val in args.attr:
        try:
            attr = attr_type(raw_attr)
        except argparse.ArgumentTypeError as exc:
            raise ValueError(str(exc)) from exc
        validated_attrs.append((attr, parse_value(raw_val)))

```

## Verification

1. `eavy put 1 user/name "Ada"` -> exits `2`, error mentions `:namespace/name`.
2. `eavy put 1 :name "Ada"` -> exits `2`, error mentions `:namespace/name`.
3. `eavy query ? :user/name "Ada"` -> succeeds; `eavy query ? ? "Ada"` -> succeeds; `eavy query ? name "Ada"` -> exits `2`.
4. `eavy new user --attr name "Ada"` -> exits `2`.

