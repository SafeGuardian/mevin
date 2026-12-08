# Skills

A skill is a folder with `SKILL.md` (YAML front matter `name` and `description`, then Markdown instructions) and optional
files. Skills live in `knowledge/skills/` of the data directory; the agent finds them with `skill_search` and reads them
with `skill_load`.

## Package format

```text
mail-assistant/
├── SKILL.md
├── manifest.yaml      # optional
├── references/
├── scripts/           # never run on install
└── tests/
```

`manifest.yaml` (or `.yml`, `.json`) may set:

| Key | Meaning |
| --- | --- |
| `version` | Shown in the skill list and in version history |
| `tools` | Tools the instructions use, e.g. `[fs_read, shell_exec]` |
| `permissions` | Other access the skill needs, e.g. `network`, `secrets` |
| `requires` | Other skills or programs it depends on |

`tools` and `permissions` are shown before install and in the skill list, together with a note when the package has
scripts. They are declarations for the reader: the security level and the policy decide what the agent may run.

## Import, export, versions

- **Import:** **Skills → Import ZIP** or **From git** (admin only). A preview lists the skills first; a git install uses
  the commit shown in the preview.
- **Export:** **Export ZIP** saves all skills, the download button on a skill saves one. Folders are named by skill id,
  so the archive imports back as is, on another Mevin too. `GET /api/skills/export?dirs=a,b`.
- **Versions:** every update keeps the replaced version; the last 10 are kept per skill. **Versions** on a skill lists
  them, **Restore** puts one back and keeps the current one in history. Deleting a skill deletes its history.
  `GET /api/skills/{id}/versions`, `POST /api/skills/{id}/versions/{version}/restore` (admin only).
