import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "skills", "update-check", "scripts", "update_check.py")
FIXTURE = os.path.join(HERE, "fixtures", "CHANGELOG.sample.md")

spec = importlib.util.spec_from_file_location("update_check", SCRIPT)
uc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(uc)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def lines_of(texts, version="9.9.9"):
    return [uc.Line(version, i + 1, t) for i, t in enumerate(texts)]


class Env:
    """Context manager that points CLAUDE_CONFIG_DIR at a temp folder."""

    def __init__(self, home):
        self.home = home

    def __enter__(self):
        self.old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.home
        return self

    def __exit__(self, *exc):
        if self.old is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old


class VersionTests(unittest.TestCase):
    def test_version_order(self):
        self.assertLess(uc.version_key("2.1.9"), uc.version_key("2.1.10"))
        self.assertEqual(uc.version_key("2.1.336"), (2, 1, 336))

    def test_dist_tags_list_and_dict(self):
        self.assertEqual(uc.merge_dist_tags([{"latest": "2.1.336", "stable": "2.1.332"}]),
                         {"latest": "2.1.336", "stable": "2.1.332"})
        self.assertEqual(uc.merge_dist_tags({"latest": "2.1.336", "x": "not a version"}), {"latest": "2.1.336"})
        self.assertEqual(uc.merge_dist_tags("garbage"), {})


class ChangelogTests(unittest.TestCase):
    def setUp(self):
        with open(FIXTURE, encoding="utf-8") as f:
            self.sections = uc.parse_changelog(f.read())

    def test_sections_and_continuation_lines(self):
        self.assertEqual([s.version for s in self.sections], ["2.1.336", "2.1.335", "2.1.334"])
        status = [ln for ln in self.sections[0].lines if ln.text.startswith("Fixed the status line")][0]
        self.assertIn("total_input_tokens / context_window_size", status.text)  # the continuation line was joined
        self.assertEqual(len(self.sections[0].lines), 10)

    def test_select_between_installed_and_target(self):
        picked = uc.select_sections(self.sections, "2.1.334", "2.1.336")
        self.assertEqual([s.version for s in picked], ["2.1.336", "2.1.335"])
        self.assertEqual([s.version for s in uc.select_sections(self.sections, "2.1.335", "2.1.336")], ["2.1.336"])
        self.assertEqual(uc.select_sections(self.sections, "2.1.336", "2.1.336"), [])


class IgnoreTests(unittest.TestCase):
    def test_defaults_and_overrides(self):
        prefixes = uc.ignore_prefixes({})
        self.assertIn("[VSCode]", prefixes)
        self.assertEqual("Windows:" in prefixes, not sys.platform.startswith("win"))
        self.assertEqual(uc.ignore_prefixes({"ignore_prefixes": ["[X]"]}), ["[X]"])
        self.assertEqual(uc.ignore_prefixes({}, no_ignore=True), [])


class EvidenceTests(unittest.TestCase):
    def test_groups_by_path_and_caps(self):
        self.assertEqual(uc.fmt_evidence(["a.js:3", "a.js:9", "b.js:1", "plugin (2 files)"]),
                         "a.js:3,9; b.js:1; plugin (2 files)")
        many = [f"f{i}.js:1" for i in range(15)]
        self.assertTrue(uc.fmt_evidence(many, cap=4).endswith("(+11 more)"))


class UserCheckTests(unittest.TestCase):
    def test_scan_skips_backups_and_node_modules(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "bar.sh"), "echo hi\nused_percentage=1\n")
            write(os.path.join(d, "bar.sh.bak-20260101"), "used_percentage\n")
            write(os.path.join(d, "node_modules", "x", "y.js"), "used_percentage\n")
            chk = {"name": "t", "files": [os.path.join(d, "**", "*")], "regex": "used_percentage"}
            notes = []
            evidence, scanned = uc.scan_check_files(chk, notes)
            self.assertEqual(scanned, 1)
            self.assertEqual(evidence, [os.path.join(d, "bar.sh") + ":2"])
            self.assertEqual(notes, [])

    def test_strong_weak_and_keyword_only(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "bar.sh"), "x=used_percentage\n")
            cfg = {"checks": [
                {"name": "bar", "files": [os.path.join(d, "bar.sh")], "regex": "used_percentage", "keywords": "used_percentage|status line"},
                {"name": "unused", "files": [os.path.join(d, "bar.sh")], "regex": "nothing_here", "keywords": "freeze"},
                {"name": "rc", "keywords": "Remote Control"},
                {"name": "missing", "files": [os.path.join(d, "none.sh")], "regex": "x", "keywords": "zzz"},
            ]}
            lines = lines_of(["Fixed the status line", "Fixed a freeze", "Fixed Remote Control on mobile", "Fixed a typo"])
            entries, notes, summary = {}, [], []
            uc.run_user_checks(cfg, lines, entries, notes, summary)
            by_text = {e.line.text: e for e in entries.values()}
            self.assertTrue(by_text["Fixed the status line"].strong)
            self.assertFalse(by_text["Fixed a freeze"].strong)
            self.assertFalse(by_text["Fixed Remote Control on mobile"].strong)
            self.assertNotIn("Fixed a typo", by_text)
            self.assertTrue(any('"missing"' in n for n in notes))

    def test_invalid_regex_is_a_note_not_a_crash(self):
        notes = []
        uc.run_user_checks({"checks": [{"name": "bad", "keywords": "(unclosed"}]}, lines_of(["x"]), {}, notes, [])
        self.assertTrue(any("invalid regex" in n for n in notes))


class SettingsTests(unittest.TestCase):
    def run_settings(self, data, texts):
        with tempfile.TemporaryDirectory() as d:
            path = write(os.path.join(d, "settings.json"), json.dumps(data, indent=2))
            entries = {}
            uc.run_settings_checks({"settings_files": [path]}, lines_of(texts), entries, [], [])
            return {e.line.text: [r["label"] for r in e.reasons] for e in entries.values()}

    def test_keys_events_env_and_generic_words(self):
        data = {"statusLine": {"type": "command"}, "allow": 1, "env": {"MY_SETTING_VAR": "1"},
                "hooks": {"PreToolUse": [], "Stop": []}, "permissions": {"defaultMode": "bypassPermissions"}}
        hits = self.run_settings(data, [
            "Fixed the status line's used_percentage",             # camelCase key written as words
            "Fixed `PreToolUse` hooks that print nothing",         # multi-word event
            "Fixed Stop not ending a turn",                        # single-word event without hook context
            "Fixed a turn that hit its Stop-hook limit",           # single-word event with hook context
            "Added MY_SETTING_VAR support",                        # env var, exact word
            "Added MY_SETTING_VAR_TWO support",                    # not the same variable
            "Fixed bypassPermissions in headless runs",            # value of defaultMode
            "Fixed a rule to allow every request",                 # generic word without backticks
            "Fixed the `allow` list when empty",                   # generic word as code
        ])
        self.assertIn("Fixed the status line's used_percentage", hits)
        self.assertIn("Fixed `PreToolUse` hooks that print nothing", hits)
        self.assertNotIn("Fixed Stop not ending a turn", hits)
        self.assertIn("Fixed a turn that hit its Stop-hook limit", hits)
        self.assertIn("Added MY_SETTING_VAR support", hits)
        self.assertNotIn("Added MY_SETTING_VAR_TWO support", hits)
        self.assertIn("Fixed bypassPermissions in headless runs", hits)
        self.assertNotIn("Fixed a rule to allow every request", hits)
        self.assertIn("Fixed the `allow` list when empty", hits)

    def test_evidence_has_the_line_number(self):
        with tempfile.TemporaryDirectory() as d:
            path = write(os.path.join(d, "settings.json"), '{\n  "a": 1,\n  "statusLine": {}\n}\n')
            matchers = uc.settings_matchers(path, open(path).read(), json.load(open(path)))
            evidence = [ev for label, _, _, ev in matchers if "statusLine" in label][0]
            self.assertEqual(evidence, [path + ":3"])

    def test_unreadable_settings_is_a_note(self):
        notes = []
        uc.run_settings_checks({"settings_files": ["/nonexistent/settings.json"]}, lines_of(["x"]), {}, notes, [])
        self.assertEqual(len(notes), 1)


class ClaudeCallTests(unittest.TestCase):
    def test_finds_calls_and_flags(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "run.sh"),
                  "#!/bin/sh\n# claude -p in a comment is not a call\n"
                  'claude -p --model haiku --tools "" "hello"\n'
                  "mkdir -p /tmp/x\n")
            write(os.path.join(d, "job.py"),
                  'import subprocess\nsubprocess.run(["claude",\n    "-p", "--setting-sources", "",\n    "--strict-mcp-config"])\n')
            write(os.path.join(d, "robot.mjs"),
                  "execFileSync(HOME + '/.local/bin/claude-wrapper', ['-p', '--resume', id, prompt])\n")
            write(os.path.join(d, "old.sh.bak-1"), "claude -p --tools x\n")
            write(os.path.join(d, "out.log"), "claude -p --tools x\n")
            write(os.path.join(d, "node_modules", "m", "i.js"), "claude -p --tools x\n")
            write(os.path.join(d, "notes.sh"), "echo claude is great; mkdir -p x\n")
            write(os.path.join(d, "noext"), "#!/bin/sh\nclaude --print --permission-mode plan \"x\"\n")
            calls, scanned = uc.find_claude_calls([d], uc.WATCH_FLAGS)
            found = {os.path.basename(p): (n, flags) for p, n, flags in calls}
            self.assertEqual(sorted(found), ["job.py", "noext", "robot.mjs", "run.sh"])
            self.assertEqual(found["run.sh"], (3, {"--model", "--tools"}))
            self.assertEqual(found["job.py"][1], {"--setting-sources", "--strict-mcp-config"})
            self.assertEqual(found["robot.mjs"][1], {"--resume"})
            self.assertEqual(found["noext"][1], {"--permission-mode"})

    def test_flags_and_headless_lines_match_the_changelog(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "run.sh"), 'claude -p --tools "" --model haiku "hello"\n')
            lines = lines_of(["Fixed `--tools` ignoring an empty list", "Fixed `claude -p` hanging at exit",
                              "Fixed `--tools-extra` being refused", "Fixed `--resume` loading", "Fixed a typo"])
            entries, notes, summary = {}, [], []
            uc.run_claude_p_checks({"script_dirs": [d]}, lines, entries, notes, summary)
            labels = {e.line.text: " | ".join(r["label"] for r in e.reasons) for e in entries.values()}
            self.assertIn("with `--tools`", labels["Fixed `--tools` ignoring an empty list"])
            self.assertIn("scripts that call `claude -p`", labels["Fixed `claude -p` hanging at exit"])
            self.assertNotIn("Fixed `--tools-extra` being refused", labels)
            self.assertNotIn("Fixed `--resume` loading", labels)  # the call does not use --resume
            self.assertNotIn("Fixed a typo", labels)

    def test_missing_folder_is_a_note(self):
        notes = []
        uc.run_claude_p_checks({"script_dirs": ["/nonexistent/folder"]}, lines_of(["x"]), {}, notes, [])
        self.assertTrue(any("does not exist" in n for n in notes))


def make_plugin(home, name, with_bin=False, mods_source=None):
    root = os.path.join(home, "plugins", "cache", "m", name, "1.0.0")
    os.makedirs(root, exist_ok=True)
    if mods_source is not None:
        write(os.path.join(root, "hooks", "hooks.json"), json.dumps({"modules": ["./register.ts"]}))
        write(os.path.join(root, "hooks", "register.ts"), mods_source)
        write(os.path.join(root, "hooks", "node_modules", "dep", "i.js"), "$.process.open(x)\n")
    if with_bin:
        write(os.path.join(root, "bin", "tool"), "#!/bin/sh\n")
    return root


def register_plugins(home, roots):
    data = {"version": 2, "plugins": {f"{os.path.basename(os.path.dirname(r))}@m": [{"installPath": r}] for r in roots}}
    write(os.path.join(home, "plugins", "installed_plugins.json"), json.dumps(data))


class PluginScanTests(unittest.TestCase):
    def test_mods_api_names_and_matching(self):
        with tempfile.TemporaryDirectory() as home, Env(home):
            src = "const a = await $.store.get('k')\nawait $.process.run(['ls'])\n"
            register_plugins(home, [make_plugin(home, "alpha", mods_source=src), make_plugin(home, "beta")])
            plugins = uc.installed_plugins()
            self.assertEqual(len(plugins), 2)
            uses, n_mods = uc.scan_mods(plugins)
            self.assertEqual(n_mods, 1)
            self.assertEqual(uses["$.store.get"], ["alpha/hooks/register.ts:1"])
            self.assertEqual(uses["$.process.run"], ["alpha/hooks/register.ts:2"])
            self.assertNotIn("$.process.open", uses)  # node_modules is skipped
            lines = lines_of(["Fixed `$.store.get` returning stale data",      # exact API: hit
                              "Added for mods: `$.process.open` for children",   # same namespace, other method: weak
                              "Changed `$.store` to reject big values",          # whole namespace: hit
                              "Fixed fullscreen links that mods draw",           # general mention: weak
                              "Fixed a typo"])
            entries, summary = {}, []
            uc.run_mods_checks(plugins, lines, entries, summary)
            by_text = {e.line.text: e for e in entries.values()}
            self.assertTrue(by_text["Fixed `$.store.get` returning stale data"].strong)
            self.assertFalse(by_text["Added for mods: `$.process.open` for children"].strong)
            self.assertIn("$.process.run", by_text["Added for mods: `$.process.open` for children"].reasons[0]["label"])
            self.assertTrue(by_text["Changed `$.store` to reject big values"].strong)
            self.assertFalse(by_text["Fixed fullscreen links that mods draw"].strong)
            self.assertNotIn("Fixed a typo", by_text)

    def test_plugins_with_bin(self):
        with tempfile.TemporaryDirectory() as home, Env(home):
            register_plugins(home, [make_plugin(home, "alpha", with_bin=True), make_plugin(home, "beta")])
            plugins = uc.installed_plugins()
            self.assertEqual(uc.plugins_with_bin(plugins), ["alpha@m (1 file)"])
            lines = lines_of(["Added a validate warning for files in its `bin/` folder", "Fixed a typo"])
            entries = {}
            uc.run_bin_checks(plugins, lines, entries, [])
            (entry,) = entries.values()
            self.assertTrue(entry.strong)
            self.assertEqual(entry.reasons[0]["evidence"], ["alpha@m (1 file)"])

    def test_no_installed_plugins_file(self):
        with tempfile.TemporaryDirectory() as home, Env(home):
            self.assertEqual(uc.installed_plugins(), [])


DEBUG_SAMPLE = """\
2026-12-03T13:02:42.444Z [WARN] Agent file x.md has a frontmatter key Claude Code does not recognize
2026-12-03T13:02:43.233Z [DEBUG] hooks module alpha@m loaded (worker, environment 1, tier user); events: session.start
2026-12-03T13:02:43.240Z [DEBUG] hooks module beta@m loaded (worker, environment 2, tier user); events: session.start
2026-12-03T13:02:43.949Z [ERROR] MCP server "fusion" Connection failed (ECONNREFUSED)
2026-12-03T13:02:44.100Z [WARN] event-loop-stall: 1200ms
2026-12-03T13:02:49.102Z [WARN] Skill listing over budget: 153 skills, 63908 chars
"""


class DebugLogTests(unittest.TestCase):
    def test_counts_leave_out_event_loop_stall(self):
        parsed = uc.parse_debug(DEBUG_SAMPLE)
        self.assertEqual(len(parsed["ERROR"]), 1)
        self.assertEqual(len(parsed["WARN"]), 2)
        self.assertEqual(parsed["mods"], {"alpha@m", "beta@m"})

    def test_compare_lists_differences(self):
        old = uc.parse_debug(DEBUG_SAMPLE)
        new = uc.parse_debug(DEBUG_SAMPLE.replace("153 skills, 63908", "160 skills, 64999")
                             + "2026-12-03T13:02:50.000Z [ERROR] A brand new failure\n"
                             + "2026-12-03T13:02:43.500Z [DEBUG] hooks module gamma@m loaded (worker)\n")
        report = "\n".join(uc.compare_debug(old, new))
        self.assertIn("errors 1 -> 2", report)
        self.assertIn("warnings 2 -> 2", report)  # numbers are normalized, so this warning is the same one
        self.assertIn("A brand new failure", report)
        self.assertIn("mods only in the new version: gamma@m", report)

    def test_request_ids_do_not_count_as_differences(self):
        a = uc.parse_debug("2026-12-03T13:02:43.949Z [ERROR] API error x-client-request-id=6c3f0a1e-5b2d-4e8f-9a7c-1d2e3f4a5b6c (call)\n")
        b = uc.parse_debug("2026-12-03T13:02:44.949Z [ERROR] API error x-client-request-id=0d9e8c7b-6a5f-4e3d-8c2b-1a0f9e8d7c6b (call)\n")
        report = "\n".join(uc.compare_debug(a, b))
        self.assertNotIn("only in", report)


def run_script(args, env_extra=None, cwd=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, SCRIPT] + args, capture_output=True, text=True, env=env, cwd=cwd, timeout=300)
    return p.returncode, p.stdout, p.stderr


@unittest.skipIf(sys.platform.startswith("win"), "the end-to-end runs use a POSIX home folder")
class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.claude = os.path.join(self.home, ".claude")
        os.makedirs(self.claude)
        write(os.path.join(self.claude, "statusline.sh"), "#!/bin/sh\njq .context_window.used_percentage\n")
        write(os.path.join(self.claude, "settings.json"),
              json.dumps({"statusLine": {"type": "command", "command": "statusline.sh"}, "env": {"MY_SETTING_VAR": "1"},
                          "hooks": {"Stop": []}}, indent=2))
        make_plugin(self.claude, "alpha", with_bin=True)
        register_plugins(self.claude, [os.path.join(self.claude, "plugins", "cache", "m", "alpha", "1.0.0")])
        write(os.path.join(self.tmp.name, "scripts", "robot.sh"), 'claude -p --resume abc "go"\n')
        self.config = write(os.path.join(self.tmp.name, "checks.json"), json.dumps({
            "claude_binary": "claude",
            "update_command": "my-update-command",
            "answer": {"language": "Portuguese", "headings": ["pode quebrar", "melhora", "nao afeta"]},
            "script_dirs": [os.path.join(self.tmp.name, "scripts")],
            "checks": [{"name": "status line", "files": ["~/.claude/statusline.sh"],
                        "regex": "used_percentage", "keywords": "used_percentage|status line"}],
        }))
        self.env = {"HOME": self.home, "CLAUDE_CONFIG_DIR": self.claude}

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, *more):
        return ["--installed", "2.1.335", "--target", "2.1.336", "--changelog", FIXTURE, "--skip-npm",
                "--config", self.config] + list(more)

    def test_report(self):
        rc, out, err = run_script(self.args(), self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("installed: 2.1.335", out)
        self.assertIn("target: 2.1.336", out)
        # [VSCode] and [web] lines, and the Windows: line on this OS, are counted as ignored, never matched
        self.assertNotIn("status line of the plan tab", out)
        self.assertNotIn("status line flicker", out)
        self.assertIn("other IDE/OS ignored", out)
        self.assertIn("statusline.sh:2", out)                       # the check's local evidence
        self.assertIn("settings.json key `statusLine`", out)        # the automatic settings check
        self.assertIn("alpha@m (1 file)", out)                      # plugin with bin/
        self.assertIn("scripts that call `claude -p` with `--resume`", out)
        self.assertIn("Language: Portuguese", out)
        # a 0.1.0 config with three headings gets the default third heading inserted
        self.assertIn("1) pode quebrar  2) melhora  3) Other news worth knowing (from OTHER LINES", out)
        self.assertIn("4) nao afeta (one line with the count", out)
        self.assertIn("== OTHER LINES (", out)
        other = out.split("== OTHER LINES (", 1)[1].split("== SCANNED ==", 1)[0]
        self.assertNotIn("status line of the plan tab", other)      # ignored IDE lines stay out
        self.assertNotIn("used_percentage", other)                  # matched lines are not repeated
        self.assertIn("Update command (only offer it; run it only after the user says yes): my-update-command", out)
        self.assertIn("not run (pass --test", out)
        self.assertNotIn("Fixed the `Stop` hook not running", out)  # 2.1.335 itself is not in the range

    def test_nothing_to_compare(self):
        rc, out, err = run_script(["--installed", "2.1.336", "--target", "2.1.336", "--changelog", FIXTURE, "--skip-npm",
                                   "--config", self.config], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("nothing to compare", out)

    def test_missing_config_is_a_note_and_defaults_apply(self):
        rc, out, err = run_script(["--installed", "2.1.335", "--target", "2.1.336", "--changelog", FIXTURE, "--skip-npm",
                                   "--config", os.path.join(self.tmp.name, "nope.json")], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("no config at", out)
        self.assertIn("Language: the language the user wrote in", out)
        self.assertIn("May break here", out)

    def test_busy_machine_skips_the_sandbox(self):
        rc, out, err = run_script(self.args("--test", "--max-load", "-1"), self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("SKIPPED: load average is", out)

    def test_unreachable_changelog_is_an_error(self):
        rc, out, err = run_script(["--installed", "2.1.335", "--target", "2.1.336", "--skip-npm", "--changelog",
                                   os.path.join(self.tmp.name, "missing.md"), "--config", self.config], self.env)
        self.assertEqual(rc, 2)
        self.assertIn("cannot read", out)


@unittest.skipUnless(os.environ.get("UPDATE_CHECK_SANDBOX"), "needs npm, network and a claude on PATH; CI sets UPDATE_CHECK_SANDBOX=1")
class SandboxSmokeTest(unittest.TestCase):
    def test_real_install_in_a_temp_folder(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = write(os.path.join(d, "checks.json"), json.dumps({"claude_binary": "claude"}))
            rc, out, err = run_script(["--installed", "2.1.335", "--target", "2.1.336", "--changelog", FIXTURE,
                                       "--skip-npm", "--config", cfg, "--test", "--force"], {"HOME": d, "CLAUDE_CONFIG_DIR": os.path.join(d, ".claude")})
            print(out)
            self.assertEqual(rc, 0, err)
            self.assertIn("ok: installed 2.1.336 in a temporary folder", out)
            self.assertIn("ok: new binary says 2.1.336 (target 2.1.336)", out)
            if sys.platform == "darwin":
                self.assertIn("ok: codesign verify rc=0, TeamIdentifier=" + uc.ANTHROPIC_TEAM_ID, out)
            self.assertIn("full-settings call with the installed version", out)
            self.assertIn("full-settings call with the new version", out)



class AnswerHeadingsTest(unittest.TestCase):
    def test_four_headings_kept(self):
        self.assertEqual(uc.answer_headings(["a", "b", "c", "d"]), ["a", "b", "c", "d"])

    def test_three_headings_get_default_third(self):
        self.assertEqual(uc.answer_headings(["a", "b", "d"]), ["a", "b", uc.DEFAULT_HEADINGS[2], "d"])

    def test_bad_value_gives_defaults(self):
        self.assertEqual(uc.answer_headings(None), uc.DEFAULT_HEADINGS)
        self.assertEqual(uc.answer_headings(["a", ""]), uc.DEFAULT_HEADINGS)

if __name__ == "__main__":
    unittest.main()
