---
name: update-check
description: 'Answers "what is new in Claude Code version X, and will it break our setup?" the same way every time. Runs a script that reads the installed and latest versions, cuts the changelog between them, scans your own settings, hooks, mods, scripts that call `claude -p` and plugins for what each changelog line touches, can install the new version in a temporary folder to compare a headless run, and then answers in four groups: may break here, improves things for us, other news worth knowing, does not affect us. It never updates Claude Code by itself. Use when the user types "/update-check", says "saiu versão nova do Claude", "o que tem na versão X do Claude", "teremos problemas com a versão nova?", "vale atualizar o Claude?", "what is new in Claude Code 2.1.x", "should I update Claude Code?", "will the new version break anything?" or "alguma outra vantagem ou novidade?".'
argument-hint: "[version | latest | stable] [--test]"
version: "0.1.0"
metadata:
  author: Lucas Saldanha Werneck
  tags: [claude-code, update, changelog, upgrade, compatibility]
---

# /update-check: read the changelog against this machine, then answer in four groups.

A script does the mechanical work (versions, changelog, local scans, optional sandbox run). You read its report and answer. You never update Claude Code.

## Steps

1. Run (`${CLAUDE_PLUGIN_ROOT}` is this plugin's folder):

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/update-check/scripts/update_check.py" [--target X.Y.Z|latest|stable] [--test]
   ```

   - The user names a version: `--target <that version>`. Otherwise `latest`.
   - `--test` (installs the target in a temp folder with npm and compares a headless run with the installed version; never touches the installed binary) only when the user asks, or when a first-group hit is serious enough that a real run would settle it. The script skips it by itself when the machine is busy; do not pass `--force` unless the user asks.
   - Use the output as it is. Do not rerun it to make it shorter.

2. Read the report. `LOCAL HITS`: each changelog line with where this machine uses the thing (`file:line`, settings key, hook event, flag, mods API, plugin); the evidence only proves the user relies on the topic, whether the change breaks anything depends on the line. `WEAK`: topic matches with no file evidence. `SCANNED`: coverage; a `NOTE:` line is a gap. `SANDBOX TEST`: skipped or compared (an error present on both sides is not a regression; one only in the new version is a first-group item). `OTHER LINES`: every line with no local match (source of the third group). `HOW TO ANSWER`: language, the four headings, the update command.

3. Decide each hit from the changelog line plus the evidence together; open the file at `file:line` when the line changes a value, format, flag or default the code reads. Never guess from the line alone.
   - **May break:** the line changes, removes, tightens or renames something the evidence shows is used. Give the `file:line`, what the code does there, and what the line changes.
   - **Improves things for us:** a fix or addition for something the user uses, nothing to adapt.
   - **Other news worth knowing:** read every `OTHER LINES` entry; pick what this user would notice or use (terminal and background sessions, subagents, Remote Control, skills, plugins, mods, `/loop`, `/code-review`, Code Mode, voice dictation in their language, memory or speed, visible changes in marks, keys, prompts). One plain short line each, fixes then new features. Skip what only matters to organizations, cloud or self-hosted runners, other providers, computer use or other editors, unless the user uses it.
   - **Does not affect us:** everything else, as one line with the count; do not list. A hit whose line is about something else than the evidence goes here, counted, no comment.
   - Cannot tell: put it in the first group as "unsure" and say what you would need to look at.

4. Answer in the language and with the headings under `HOW TO ANSWER`, short: first a one-sentence verdict (safe to update, safe with one adjustment, or risky and why), then the four groups, then what was not tested and why. Always cover: the sandbox test (not run, and why), the weak lines you did not open, every `NOTE:` from `SCANNED`, and that the changelog describes intent, not every side effect.

5. Updating: only offer the update command printed under `HOW TO ANSWER`. Run it only after the user says yes in a message of their own. Never run an update, `npm i -g` or `claude update` on your own, and never replace the installed binary.

6. Installed version at or above the target: say so in one sentence and stop. Changelog or npm lookup failed: say so, show the `NOTE:` text, do not fill the gap from memory.
