# Change Request (CR) Workflow

Track every change request in `changes/` using **one Markdown file per
CR**. Do **not** maintain or edit any central index file (`TODO.md`,
`changes.json`, etc.).

## Structure & Naming

- `changes/CR-XXXX-<slug>.md` when an ID is assigned.
- `changes/draft-YYYY-MM-DD-<slug>-<owner>.md` on branches before an
  ID is assigned (rename on merge).
- Use the `USER` environment variable as the default `<owner>` (and
  `author` in frontmatter) unless specified otherwise.

Quick Rule of Thumb

Keep it draft-... while exploring, prototyping, or working alone on a
branch.

Assign CR-XXXX as soon as the team commits to tracking it or merging
it to main.


## Examples

### With an ID (`changes/CR-0142-oauth-refresh.md`)

```markdown
---
id: CR-0142
title: Support OAuth refresh token rotation
status: in-progress
author: alice
agent: claude-code
branch: feat/cr-0142-oauth-refresh
created: 2026-12-22
---

Rotate refresh tokens on single-use endpoints.

- [ ] Old refresh token is invalidated immediately
- [ ] Unit tests pass
```

### Without an ID (changes/draft-2026-12-22-csv-export-fix-bob.md)

```markdown
---
id: draft
title: Fix UTF-8 encoding in CSV export
status: draft
author: bob
agent: codex
branch: fix/csv-export-utf8
created: 2026-12-22
---

Ensure exported CSV files preserve accented characters in Excel.

- [ ] Include UTF-8 BOM in export output
```
