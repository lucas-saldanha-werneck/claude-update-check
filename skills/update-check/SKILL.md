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

## Purpose

Say what changed in Claude Code between the installed version and a newer one, and which changes touch this user's setup, using the same method every time. A script does the mechanical work (versions, changelog, local scans, optional sandbox run). You read its report and answer. You never update Claude Code.

## Prerequisites

- Python 3.9+ and network access (npm registry, raw.githubusercontent.com).
- A config file `~/.config/claude-update-check/checks.json` is optional. Without it only the automatic checks run; the report says so. `checks.example.json` in the plugin folder shows every key.
- Node and npm only for `--test`.

## Instructions

1. Run the script (`${CLAUDE_PLUGIN_ROOT}` is this plugin's folder):

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/update-check/scripts/update_check.py" [--target X.Y.Z|latest|stable] [--test]
   ```

   - The user names a version ("what is in 2.1.340?"): pass `--target 2.1.340`. Otherwise the target is `latest`.
   - Add `--test` only when the user asks for a test, or when a hit in the first group is serious enough that a real run would settle it. The script skips the test by itself when the machine is busy (load average above 20) and says so; do not pass `--force` unless the user asks.
   - Use the output as it is. Do not rerun the script to make it shorter.

2. Read the report, top to bottom:
   - Header: installed version, npm dist-tags (`latest`, `stable`, `next`), target, and how many changelog lines were ignored (other IDEs and other operating systems), matched, weak or unrelated.
   - `LOCAL HITS`: each changelog line followed by where this machine uses the thing (`file:line`, a `settings.json` key, a hook event, a flag used by a `claude -p` call, a mods API name, plugins with a `bin/` folder). The evidence only proves that the user relies on the topic. Whether the change breaks anything depends on what the line says.
   - `WEAK`: lines that mention a topic from the config or about mods, with no local file evidence.
   - `SCANNED`: what was covered. A `NOTE:` line is a gap (a folder or file that was not found, an invalid regex, a missing config).
   - `SANDBOX TEST`: skipped, or the result of installing the target in a temporary folder and comparing a headless run with the installed version.
   - `OTHER LINES`: every changelog line with no local match (other IDEs and operating systems are already left out). This is where the third group comes from.
   - `HOW TO ANSWER`: the language, the four group headings and the update command, taken from the user's config.

3. Decide each local hit by reading the changelog line and the local evidence together. Open the file at the `file:line` when the line says something changed in a value, a format, a flag or a default that the code reads. Do not guess from the line alone.
   - May break: the line changes, removes, tightens or renames something the evidence shows is used (a value the script reads now means something else, a flag is refused, a check now fails, a warning becomes an error). State the `file:line`, what the code does there, and what the changelog line changes.
   - Improves things for us: a fix or addition for something the user uses, with nothing to adapt.
   - Other news worth knowing: read every line under `OTHER LINES` and pick the fixes and new features this user would notice or use: things they run (terminal sessions, background sessions and subagents, Remote Control from the phone, skills, plugins, mods, `/loop`, `/code-review`, Code Mode, voice dictation in their language), memory or speed on their machine, and visible changes to how Claude Code looks or behaves (new marks, keys, prompts). One short line each, in plain words, grouped as fixes then new features. Leave out what only matters to organizations, cloud or self-hosted runners, other providers, computer use or other editors, unless the user uses it. This group answers "anything else?" before the user has to ask.
   - Does not affect us: every other line. Give one line with the count of what is left. Do not list them.
   - A hit whose line is about something else than the evidence (for example a keyword matched in an unrelated sentence) goes to "does not affect us", counted, with no comment.
   - When you cannot tell, put it in the first group and write "unsure" and what you would need to look at.

4. Answer in the language and with the group headings printed under `HOW TO ANSWER`. Keep it short: first the verdict in one sentence (safe to update, safe with one adjustment, or risky and why), then the four groups, then what was not tested and why. Always cover in that last part: the sandbox test (not run, and why), the weak lines you did not open, every `NOTE:` from `SCANNED`, and that the changelog describes intent, not every side effect.

5. Updating: say how to update only by offering the update command printed under `HOW TO ANSWER`. Run it only after the user says yes in a message of their own. Never run an update, `npm i -g`, or `claude update` on your own, and never replace the installed binary.

6. If the installed version is already at or above the target, say so in one sentence and stop. If the changelog or the npm lookup failed, say that, show the `NOTE:` text, and do not fill the gap from memory.

## The sandbox test

`--test` installs the target version with npm into a temporary folder, never over the installed one, and deletes the folder at the end. It then:

- checks that the new binary reports the target version and (macOS) that its code signature verifies with Anthropic's team identifier;
- makes one locked call (no settings, no MCP servers, no tools, no session saved) to see that the version starts and answers;
- makes one full-settings call on the installed and on the new version, with `--debug-file`, and compares the number of `[ERROR]` and `[WARN]` lines (`event-loop-stall` warnings are machine load and are left out) and the list of `hooks module ... loaded` lines.

The same errors on both sides (for example an MCP server that is down on both) are not a regression. An error or a missing hooks module only in the new version is a first-group item. The three calls use the cheapest model and a one-word prompt.

## Examples

User: "saiu versão nova do Claude, vale atualizar?" Run the script with no arguments, read the report, answer in the configured language:

```
Dá para atualizar, com um ajuste: ... (one sentence)

pode quebrar aqui
- 2.1.336: "<changelog line>" -> <file:line> lê <valor>; a mudança altera <o quê>. Ajuste: ...

melhora para nós
- 2.1.336: "<changelog line>" (afeta <onde>)

não nos afeta
- 140 linhas sem relação com o nosso uso.

Não testei: --test (a máquina estava ocupada, carga 38). ...
Para atualizar: <update command>. Quer que eu rode?
```

## Limitations

- It reads the public changelog, which says what the maintainers chose to list. A change that is not written there is invisible to it.
- The scans are text matches. A keyword can match an unrelated sentence, and a flag set in a variable or built at run time is not seen. Calls to `claude -p` are found by pattern in the configured folders only.
- The installed version and plugin list come from the running machine; a project's own `.claude/settings.json` is not scanned unless it is listed in `settings_files`.
- `--test` needs a login to make its model calls. Without one, the calls fail on both sides and the comparison says so.
