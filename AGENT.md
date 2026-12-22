# Change Workflow

Track every change request in `changes/` using **one file per
change**. Do **not** maintain or edit any central index file
(`TODO.md`, `changes.json`, etc.).

## Structure & Naming

- `changes/<owner>-<YYYY-MM-DD>-<slug>.md` — one Markdown file per
  change request, named `<owner>-<date>-<slug>`.
- Use the `USER` environment variable as the default `<owner>` (and
  `author` in frontmatter) unless specified otherwise.

To create a change, copy one of the examples below, rename it
`<owner>-<YYYY-MM-DD>-<slug>.md`, and fill in the frontmatter.

## Examples

### `changes/alice-2026-12-22-oauth-refresh.md`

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

### `changes/bob-2026-12-22-csv-export-fix.md`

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
