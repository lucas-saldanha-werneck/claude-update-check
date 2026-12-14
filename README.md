# claude-update-check

[![CI](https://github.com/lucas-saldanha-werneck/claude-update-check/actions/workflows/test.yml/badge.svg)](https://github.com/lucas-saldanha-werneck/claude-update-check/actions/workflows/test.yml)
[![License](https://img.shields.io/github/license/lucas-saldanha-werneck/claude-update-check)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.1.0-blue)](CHANGELOG.md)
[![plugin score](https://img.shields.io/badge/plugin%20score-95.0%20A-brightgreen)](https://github.com/NVIDIA/SkillEvaluator)

A Claude Code skill that answers "what is new in the latest Claude Code, and will it break my setup?"
the same way every time. A script reads the changelog between your installed version and the new one
and matches every line against what you actually use. Claude reads the report and answers in three
groups: may break here, improves things for us, other news worth knowing, does not affect us.

Claude Code ships often and the changelog has about 200 lines per release, most of them about
things you never touch. Reading it by hand each time is slow, and asking a model to "check the
changelog" gives a different answer each time. Here the matching is done by a script with fixed
rules, and the model only judges the few lines that hit something of yours.

## What you get

`/update-check` on a machine that is on 2.1.335, with 2.1.336 out (copied from a real run on a demo
home folder, trimmed):

```
CLAUDE CODE UPDATE CHECK (claude-update-check 0.1.0)
installed: 2.1.335 (claude)
npm dist-tags: latest 2.1.336 | next 2.1.336 | stable 2.1.332
target: 2.1.336 (latest)
changelog: 1 version (2.1.336 .. 2.1.336), 182 lines: 92 other IDE/OS ignored, 10 local hits, 6 weak, 74 unrelated

== LOCAL HITS (10): the changelog line, then where this machine uses it ==
[2.1.336] Fixed the status line's `used_percentage` and `remaining_percentage` to count against the auto-compact window, like `/context`; ...
    - check "status line reads context %": ~/.claude/statusline.sh:3
    - settings.json key `statusLine`: ~/.claude/settings.json:2
[2.1.336] Added a `claude plugin validate` warning for a plugin with files in its `bin/` folder, ...
    - check "my repos' CI validates plugins": ~/code/app/.github/workflows/ci.yml:4
    - installed plugins with a bin/ folder: pdf-tools@m (1 file)
[2.1.336] Fixed `claude -p --resume` and `--continue` failing when the session's saved name in its file isn't text
    - scripts that call `claude -p` (1 call, list under SCANNED): ~/bin/nightly-report:2
...
== SANDBOX TEST ==
not run (pass --test to install the target in a temporary folder and compare a headless run)
```

Claude turns that into an answer in this shape (written by hand to show the format, not a recorded run):

```
You can update, with one adjustment: the status line number will change.

May break here
- 2.1.336: used_percentage now counts against the auto-compact window, not the full window.
  ~/.claude/statusline.sh:3 prints that value as "ctx N%", so the number will read higher than today.
  To keep the old meaning, use total_input_tokens / context_window_size.
- 2.1.336: `claude plugin validate` warns about files in a plugin's bin/ folder, and --strict fails.
  Affects pdf-tools@m; your CI runs `plugin validate` (~/code/app/.github/workflows/ci.yml:4), so
  keep that job on a pinned Claude Code version or move the script out of bin/.

Improves things for us
- 2.1.336: `claude -p` no longer waits up to 30 seconds at exit when a plugin's npm registry is
  unreachable (your ~/bin/nightly-report calls `claude -p`).

Does not affect us
- 74 lines have nothing to do with how you use Claude Code.

Not tested: --test (machine busy), 6 lines about Remote Control (no local file to check).
To update: `claude update`. Want me to run it?
```

## Install

```
/plugin marketplace add lucas-saldanha-werneck/lucas-tools
/plugin install update-check@lucas-tools
```

Or from this repository alone:

```
/plugin marketplace add lucas-saldanha-werneck/claude-update-check
/plugin install update-check@update-check
```

The plugin is named `update-check` because `claude plugin validate` does not accept third-party
names that start with `claude-`.

## Use

```
/update-check:update-check [version | latest | stable] [--test]
```

Or ask in plain words: "what is new in Claude Code 2.1.340?", "should I update Claude Code?",
"saiu versão nova do Claude", "teremos problemas com a versão nova?". The script also runs on its
own:

```
python3 skills/update-check/scripts/update_check.py [--target X.Y.Z|latest|stable] [--test]
```

Python 3.9+ and nothing else (standard library only). Run it with `--help` for every option.

## What it checks

1. **Versions.** The installed version (`<claude_binary> --version`) and the npm dist-tags
   (`npm view @anthropic-ai/claude-code dist-tags --json`: `latest`, `stable`, `next`). The default
   target is `latest`.
2. **Changelog.** `CHANGELOG.md` from `anthropics/claude-code` is downloaded to a temporary file, and
   the sections after your installed version, up to the target, are cut out. Lines for other IDEs
   (`[VSCode]`, `[JetBrains]`), the web, and operating systems you are not on (`Windows:`, `macOS:`,
   `Linux:`) are counted but not matched (`--no-ignore` matches them too).
3. **Your own checks**, from the config file (below): each one names files, a regex for what you
   use, and keywords to look for in the changelog. A changelog line that matches the keywords is
   shown with the `file:line` where the regex matches.
4. **Automatic checks, no config needed:**
   - keys in `~/.claude/settings.json`: top-level keys, hook events (`SessionStart`, `Stop`, ...),
     `permissions` keys and default mode, and `env` variable names;
   - flags used by `claude -p` calls found in your `script_dirs` (`--tools`, `--allowedTools`,
     `--disallowedTools`, `--strict-mcp-config`, `--setting-sources`, `--permission-mode`,
     `--dangerously-skip-permissions`, `--resume`, `--continue`, and others), plus the lines about
     `claude -p` and headless runs in general;
   - mods API names (`$.process.run`, `$.store.get`, ...) used by the hooks modules of your
     installed plugins, against the changelog's mods lines;
   - installed plugins that have a `bin/` folder.

A line is a **local hit** when something was found on your machine, and **weak** when it only
mentions a topic from your config or about mods. Backups (`*.bak*`) and `node_modules` are skipped
everywhere.

## Config

`~/.config/claude-update-check/checks.json` (copy `checks.example.json`; every key is optional):

| Key | What it does |
|---|---|
| `claude_binary` | The Claude Code you run (default `claude`). Use the path when the binary lives somewhere fixed. |
| `update_command` | Printed at the end of the report; Claude only offers it and runs it after you say yes. |
| `answer` | `language` and four `headings` Claude uses in its answer (three still work: the default third heading is added). |
| `script_dirs` | Folders with scripts that call `claude -p` (also globs). |
| `settings_files` | Settings files to read (default `~/.claude/settings.json`). |
| `plugin_dirs` | Extra plugin folders (globs) to look at for `bin/`, besides the installed ones. |
| `ignore_prefixes` | Replaces the default list of changelog prefixes that are skipped. |
| `watch_flags` | Replaces the list of `claude -p` flags that are matched. |
| `test_max_load` | `--test` is skipped above this load average (default 20). |
| `checks` | Your own checks: `name`, `files` (globs), `regex`, `keywords`. With `keywords` only, matching lines are listed as weak. |

## The `--test` sandbox

`--test` goes one step further, and never touches the Claude Code you run:

1. `npm i --no-audit --no-fund @anthropic-ai/claude-code@<target>` into a temporary folder. If its
   `--version` says the native binary is not installed, `install.cjs` is run (as `npm i` sometimes
   skips it).
2. On macOS, `codesign --verify` and the signing team (`Q6L2SF6YDW`) of the new binary.
3. A locked call (`claude -p --model haiku --setting-sources '' --strict-mcp-config --tools ''
   --no-session-persistence -- "Reply only: ok"`) to see that it starts and answers.
4. A full-settings call on **both** the installed and the new version with `--debug-file`, from
   `/private/tmp`, and a comparison of the number of `[ERROR]` and `[WARN]` lines (`event-loop-stall`
   warnings are machine load and are left out) and of the `hooks module <name> loaded` lines.

The calls use `haiku` and a one-word prompt. The test is skipped, with the reason in the report,
when the load average is above `test_max_load` (`--force` overrides it). The temporary folder is
deleted at the end (`--keep` keeps it).

## Never updates

The skill and the script never update Claude Code. The report prints your `update_command`, Claude
offers it, and it runs only after you say yes.

## Tests

```
python3 -m unittest discover -s tests -v
```

The unit tests need no network. CI runs them on Linux and macOS, validates the plugin with
`claude plugin validate`, checks that the skill loads in a headless session, and runs `--test`
once against a real npm install (`UPDATE_CHECK_SANDBOX=1`).

## Uninstall

```
/plugin uninstall update-check@lucas-tools
```

## Limits

- It reads the public changelog. A change that is not written there is invisible to it.
- The scans are text matches: a keyword can match an unrelated sentence, and a flag held in a
  variable or built at run time is not seen. That is why Claude reads the line and the local file
  before it calls something a risk, and says what it could not check.
- CI runs it on Linux (Python 3.10, 3.13) and macOS (Python 3.9). Not tested on Windows.
- `--test` needs a login to make its model calls. Without one the calls fail on both sides and the
  report says so.
