# Change Workflow

Track every change request in `changes/` using **one file per
change**. Do **not** maintain or edit any central index file
(`TODO.md`, `changes.json`, etc.).

## Structure & Naming

- `changes/<YYYY-MM-DD>-<owner>-<slug>.md` — one Markdown file per
  change request, named `<YYYY-MM-DD>-<owner>-<slug>`.
- Use the `USER` environment variable as the default `<owner>` (and
  `author` in frontmatter) unless specified otherwise.
- Small/minor changes that don't warrant their own dedicated file can be
  noted in `changes/<YYYY-MM-DD>-<owner>-misc.md`.

To create a change, copy one of the examples below, rename it
`<YYYY-MM-DD>-<owner>-<slug>.md`, and fill in the frontmatter.

Files in `changes/` are a historical record. When a later change makes
an older entry stale (e.g. a rename), leave it as it was and simply
record the new change in its own file.


## Examples

### `changes/2026-12-22-alice-oauth-refresh.md`

```markdown
---
title: Support OAuth refresh token rotation
status: in-progress
author: alice
agent: codex, claude-code
branch: feat/oauth-refresh
updated: 2026-12-22
---

Rotate refresh tokens on single-use endpoints.

- [ ] Old refresh token is invalidated immediately
- [ ] Unit tests pass
```

### `changes/2026-12-22-bob-csv-export-fix.md`

```markdown
---
title: Fix UTF-8 encoding in CSV export
status: draft
author: bob
agent: codex
branch: fix/csv-export-utf8
updated: 2026-12-22
---

Ensure exported CSV files preserve accented characters in Excel.

- [ ] Include UTF-8 BOM in export output ```
