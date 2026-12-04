import json
import os
import re
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SKILL = os.path.join(ROOT, "skills", "update-check", "SKILL.md")


def load(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return json.load(f)


def tracked_text_files():
    skip = {".git", "__pycache__"}
    for dirpath, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in skip]
        for name in files:
            if name.endswith((".pyc", ".png", ".gif")):
                continue
            yield os.path.join(dirpath, name)


class PluginFilesTests(unittest.TestCase):
    def test_json_files_parse_and_agree(self):
        plugin = load(".claude-plugin", "plugin.json")
        market = load(".claude-plugin", "marketplace.json")
        self.assertEqual(plugin["name"], "update-check")
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        self.assertEqual(market["plugins"][0]["description"], plugin["description"])
        self.assertRegex(plugin["version"], r"^\d+\.\d+\.\d+$")

    def test_changelog_top_entry_is_the_plugin_version(self):
        version = load(".claude-plugin", "plugin.json")["version"]
        with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
            first = re.search(r"^## (\d+\.\d+\.\d+)", f.read(), re.M).group(1)
        self.assertEqual(first, version)
        with open(os.path.join(ROOT, "skills", "update-check", "scripts", "update_check.py"), encoding="utf-8") as f:
            self.assertIn(f'TOOL_VERSION = "{version}"', f.read())

    def test_skill_frontmatter(self):
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\n"))
        head = text.split("\n---\n", 1)[0]
        self.assertRegex(head, r"(?m)^name: update-check$")
        self.assertRegex(head, r"(?m)^description: ")
        self.assertRegex(head, r'(?m)^version: "\d+\.\d+\.\d+"$')
        for phrase in ("saiu versão nova do Claude", "teremos problemas com a versão nova?", "/update-check"):
            self.assertIn(phrase, head)

    def test_skill_keeps_its_rules(self):
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Never run an update", text)
        self.assertIn("only after the user says yes", text)
        self.assertIn("HOW TO ANSWER", text)

    def test_no_bin_folder(self):
        # since Claude Code 2.1.336, `claude plugin validate` warns about files in a plugin's bin/ (--strict fails)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "bin")))

    def test_example_config_is_valid(self):
        cfg = load("checks.example.json")
        self.assertIsInstance(cfg["checks"], list)
        for chk in cfg["checks"]:
            self.assertIn("name", chk)
            for key in ("regex", "keywords"):
                if key in chk:
                    re.compile(chk[key])
            if "files" in chk:
                self.assertIn("regex", chk)

    def test_repo_holds_no_personal_data(self):
        # built from pieces so this file does not contain what it forbids
        forbidden = ["/Us" + "ers/", "lucas" + "saldanha", "2olh" + "ares", "lux" + "volt", "99free" + "las",
                     "career" + "-ops", "claude-" + "atualiza", "context_" + "statusline", "master" + "ofpuppets"]
        for path in tracked_text_files():
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read().lower()
            for word in forbidden:
                self.assertNotIn(word.lower(), text, f"{word!r} found in {os.path.relpath(path, ROOT)}")


@unittest.skipUnless(os.environ.get("UPDATE_CHECK_LOAD"), "needs claude on PATH; CI sets UPDATE_CHECK_LOAD=1")
class LoadTest(unittest.TestCase):
    def test_skill_registers_in_a_headless_session(self):
        # The start-up event comes before any model call, so this works without a login.
        p = subprocess.run(["claude", "-p", "--setting-sources", "project", "--plugin-dir", ROOT, "--output-format",
                            "stream-json", "--verbose", "--max-turns", "1", "Reply with the word ok."],
                           capture_output=True, text=True, timeout=240)
        skills = None
        for line in p.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "system" and event.get("subtype") == "init":
                skills = event.get("skills") or []
                break
        self.assertIsNotNone(skills, "no init event in the session output")
        self.assertIn("update-check:update-check", skills)


if __name__ == "__main__":
    unittest.main()
