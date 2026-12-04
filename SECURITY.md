# Security policy

## Reporting a vulnerability

Please report security problems privately: open the **Security** tab of this repository and choose
**Report a vulnerability** (GitHub private vulnerability reporting). Please do not open a public issue
for a security problem. You will get an answer in the same thread.

## Supported versions

Only the latest release is supported. Fixes land in a new release; older versions are not patched.

## What this plugin accesses

- **What it is:** a skill (instructions for Claude) and one Python script, `skills/update-check/scripts/update_check.py`
  (standard library only). It has no hooks and no background process.
- **Reads, never writes:** your config `~/.config/claude-update-check/checks.json`, `~/.claude/settings.json` (or the files
  you list), `~/.claude/plugins/installed_plugins.json`, the `hooks/` and `bin/` folders of installed plugins, and the
  files and folders you list in the config (text files only; `*.bak*` files and `node_modules` are skipped).
- **Network:** `npm view @anthropic-ai/claude-code dist-tags` and one download of
  `https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md` (saved to a temporary file that is deleted).
  Nothing from your machine is sent.
- **`--test` (only when you pass it):** `npm install @anthropic-ai/claude-code@<target>` into a new temporary folder
  (this runs the package's own install scripts), then runs that binary: `--version`, `codesign` (macOS), one locked
  `claude -p` call, and one full-settings `claude -p` call on the installed and on the new version, from `/private/tmp`
  (or the temporary folder). The full-settings calls load your real settings, hooks, plugins and MCP servers. Each call
  sends a one-word prompt to the cheapest model, which uses a little of your plan or API credit. The temporary folder is
  deleted at the end (`--keep` keeps it). The installed Claude Code is never replaced, and the script never runs an update.
