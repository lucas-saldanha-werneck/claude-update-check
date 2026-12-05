# Changelog

All notable changes to this plugin. Versions follow `.claude-plugin/plugin.json`.

## 0.2.0 (2026-12-05)

- The answer has a fourth group, "other news worth knowing": the report now lists every changelog line with no local match under `OTHER LINES`, and the skill picks the improvements and new features this user would use, so a follow-up "anything else?" is not needed.
- `answer.headings` takes four headings. A config with the three headings of 0.1.0 still works: the default third heading is inserted.

## 0.1.0 (2026-12-04)

- First release: the `update-check` skill and its script. Versions and npm dist-tags, the changelog between the installed version and a target, local impact scan (your own checks, `settings.json` keys, `claude -p` flags, mods API names, plugins with `bin/`), and an optional `--test` sandbox.
