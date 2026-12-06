#!/usr/bin/env python3
"""claude-update-check: what changed between the installed Claude Code and a target
version, and which of those changes touch this machine's setup.

Python 3.9+, standard library only. Prints one compact plain-text report; the skill
(skills/update-check/SKILL.md) tells Claude how to read it and answer.

    update_check.py [--target VERSION|latest|stable|next] [--test] [--config FILE]

It never installs or updates the Claude Code you run. `--test` installs the target into
a temporary folder, runs it there, and deletes the folder.
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

TOOL_VERSION = "0.3.0"
CHANGELOG_URL = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
NPM_PACKAGE = "@anthropic-ai/claude-code"
ANTHROPIC_TEAM_ID = "Q6L2SF6YDW"  # Apple Developer team that signs the macOS binary
DEFAULT_CONFIG = "~/.config/claude-update-check/checks.json"
DEFAULT_MAX_LOAD = 20.0
MAX_EVIDENCE = 10

SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv"}
SKIP_FILE_GLOB = "*.bak*"
SCRIPT_EXTS = {".sh", ".bash", ".zsh", ".fish", ".command", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl"}
MODS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")

# Changelog lines with these prefixes are about other IDEs or hosts; they are counted, not matched.
DEFAULT_IGNORE_PREFIXES = ["[VSCode]", "[JetBrains]", "[Claude Code on the web]"]
OS_PREFIXES = {"Windows:": "win32", "macOS:": "darwin", "Linux:": "linux"}

# Flags worth matching against the changelog when a `claude -p` call uses them.
WATCH_FLAGS = [
    "--tools", "--allowedTools", "--disallowedTools", "--allowed-tools", "--disallowed-tools",
    "--strict-mcp-config", "--mcp-config", "--setting-sources", "--settings", "--permission-mode",
    "--dangerously-skip-permissions", "--resume", "--continue", "--model", "--fallback-model",
    "--output-format", "--input-format", "--include-partial-messages", "--max-turns",
    "--append-system-prompt", "--system-prompt", "--plugin-dir", "--add-dir", "--agents",
    "--no-session-persistence", "--session-id", "--verbose", "--debug", "--debug-file",
    "--effort", "--max-budget-usd", "--bare",
]

DEFAULT_HEADINGS = ["May break here", "Improves things for us", "Other news worth knowing", "Does not affect us"]


# ---------------------------------------------------------------------------- helpers

def claude_home():
    return os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")


def expand(path):
    return os.path.expanduser(os.path.expandvars(path))


def short(path):
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def version_key(v):
    return tuple(int(p) for p in re.findall(r"\d+", v)[:3])


def run(cmd, cwd=None, timeout=120, env=None):
    """Returns (returncode, stdout, stderr); -1 with the reason in stderr on a failure to run."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                           errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -1, "", f"timed out after {timeout}s"
    except OSError as exc:
        return -1, "", str(exc)


def read_lines(path, limit=2_000_000):
    try:
        if os.path.getsize(path) > limit:
            return []
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def skipped(path):
    parts = set(os.path.normpath(path).split(os.sep))
    return bool(parts & SKIP_DIRS) or fnmatch.fnmatch(os.path.basename(path), SKIP_FILE_GLOB)


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def last_line(text):
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def fmt_evidence(items, cap=MAX_EVIDENCE):
    """Groups "path:line" items by path; other items are printed as they are."""
    order, by_path, plain = [], {}, []
    for item in items:
        m = re.match(r"^(.*):(\d+)$", item)
        if m:
            path, n = m.groups()
            if path not in by_path:
                order.append(path)
                by_path[path] = []
            by_path[path].append(n)
        else:
            plain.append(item)
    parts = []
    for path in order:
        nums = by_path[path]
        parts.append(f"{path}:{','.join(nums[:6])}{'+' if len(nums) > 6 else ''}")
    parts += plain
    if len(parts) > cap:
        parts = parts[:cap] + [f"(+{len(parts) - cap} more)"]
    return "; ".join(parts)


# ---------------------------------------------------------------------------- config

def load_config(path):
    path = expand(path)
    if not os.path.isfile(path):
        return {}, f"no config at {short(path)}: only the automatic checks ran (copy checks.example.json there to add your own)"
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            raise ValueError("top level must be an object")
        return cfg, None
    except (OSError, ValueError) as exc:
        return {}, f"cannot read config {short(path)}: {exc}"


def ignore_prefixes(cfg, no_ignore=False):
    if no_ignore:
        return []
    if isinstance(cfg.get("ignore_prefixes"), list):
        return [str(p) for p in cfg["ignore_prefixes"]]
    prefixes = list(DEFAULT_IGNORE_PREFIXES)
    for prefix, plat in OS_PREFIXES.items():
        if not sys.platform.startswith(plat):
            prefixes.append(prefix)
    return prefixes


# ---------------------------------------------------------------------------- versions and changelog

def merge_dist_tags(data):
    """`npm view ... dist-tags --json` printed a list holding one object here; accept both shapes."""
    merged = {}
    items = data if isinstance(data, list) else [data]
    for item in items:
        if isinstance(item, dict):
            for k, v in item.items():
                if isinstance(v, str) and re.match(r"^\d+\.\d+\.\d+", v):
                    merged[k] = v
    return merged


def npm_dist_tags(notes):
    npm = shutil.which("npm")
    if not npm:
        notes.append("npm not found: dist-tags unknown")
        return {}
    rc, out, err = run([npm, "view", NPM_PACKAGE, "dist-tags", "--json"], timeout=60)
    if rc != 0:
        notes.append(f"npm view failed: {last_line(err or out)}")
        return {}
    try:
        return merge_dist_tags(json.loads(out))
    except ValueError:
        notes.append("npm view returned something that is not JSON: dist-tags unknown")
        return {}


def detect_installed(binary, notes):
    exe = expand(binary)
    if os.sep not in exe and not (os.altsep and os.altsep in exe):
        exe = shutil.which(exe) or exe
    rc, out, err = run([exe, "--version"], timeout=30)
    m = re.search(r"(\d+\.\d+\.\d+)", out)
    if rc != 0 or not m:
        notes.append(f"cannot read the installed version from `{short(exe)} --version`: {last_line(err or out)}")
        return None, exe
    return m.group(1), exe


def fetch_changelog(notes):
    """Downloads CHANGELOG.md to a temp file and returns its text (None on failure)."""
    fd, tmp = tempfile.mkstemp(prefix="claude-changelog-", suffix=".md")
    os.close(fd)
    try:
        req = urllib.request.Request(CHANGELOG_URL, headers={"User-Agent": "claude-update-check"})
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as f:
            shutil.copyfileobj(resp, f)
        with open(tmp, encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception as exc:  # network, DNS, HTTP
        notes.append(f"cannot download the changelog: {exc}")
        return None
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


class Line:
    def __init__(self, version, number, text):
        self.version = version
        self.number = number
        self.text = text

    @property
    def key(self):
        return (self.version, self.number)


class Section:
    def __init__(self, version):
        self.version = version
        self.lines = []


VERSION_HEAD = re.compile(r"^##\s+\[?v?(\d+\.\d+\.\d+)")
BULLET = re.compile(r"^\s*[-*]\s+")


def parse_changelog(text):
    sections, cur = [], None
    for n, raw in enumerate(text.splitlines(), 1):
        m = VERSION_HEAD.match(raw)
        if m:
            cur = Section(m.group(1))
            sections.append(cur)
        elif cur is None:
            continue
        elif BULLET.match(raw):
            cur.lines.append(Line(cur.version, n, BULLET.sub("", raw).strip()))
        elif raw.strip() and raw[:1] in (" ", "\t") and cur.lines:
            cur.lines[-1].text += " " + raw.strip()
    return sections


def select_sections(sections, installed, target):
    lo, hi = version_key(installed), version_key(target)
    return [s for s in sections if lo < version_key(s.version) <= hi]


# ---------------------------------------------------------------------------- hits

class Entry:
    def __init__(self, line):
        self.line = line
        self.reasons = []  # dicts: label, evidence, strong, cap

    @property
    def strong(self):
        return any(r["strong"] for r in self.reasons)


def add_reason(entries, line, label, evidence, strong, cap=MAX_EVIDENCE):
    entry = entries.setdefault(line.key, Entry(line))
    for r in entry.reasons:
        if r["label"] == label:
            return
    entry.reasons.append({"label": label, "evidence": list(evidence), "strong": strong, "cap": cap})


def compile_rx(pattern, flags, notes, what):
    try:
        return re.compile(pattern, flags)
    except re.error as exc:
        notes.append(f"{what}: invalid regex {pattern!r} ({exc})")
        return None


# -- 1. checks from the user's config

def scan_check_files(chk, notes):
    """Returns (evidence "path:line" list, number of files scanned)."""
    files = chk.get("files") or []
    if isinstance(files, str):
        files = [files]
    pattern = chk.get("regex")
    rx = compile_rx(pattern, 0, notes, f'check "{chk.get("name")}"') if pattern else None
    evidence, scanned = [], 0
    for g in files:
        for path in sorted(glob.glob(expand(g), recursive=True)):
            if not os.path.isfile(path) or skipped(path):
                continue
            scanned += 1
            if rx is None:
                evidence.append(short(path))
                continue
            for n, line in enumerate(read_lines(path), 1):
                if rx.search(line):
                    evidence.append(f"{short(path)}:{n}")
    if files and scanned == 0:
        notes.append(f'check "{chk.get("name")}": no file matched {files} (config out of date?)')
    return evidence, scanned


def run_user_checks(cfg, lines, entries, notes, summary):
    for chk in cfg.get("checks") or []:
        name = str(chk.get("name") or "unnamed check")
        kw = chk.get("keywords") or chk.get("regex")
        if not kw:
            notes.append(f'check "{name}": no keywords and no regex, skipped')
            continue
        krx = compile_rx(kw, re.I, notes, f'check "{name}" keywords')
        if krx is None:
            continue
        evidence, scanned = scan_check_files(chk, notes)
        has_scan = bool(chk.get("files"))
        summary.append(f'check "{name}": {plural(scanned, "file")} scanned, {plural(len(evidence), "local match")}' if has_scan
                       else f'check "{name}": keywords only (no local scan configured)')
        for line in lines:
            if krx.search(line.text):
                if evidence:
                    add_reason(entries, line, f'check "{name}"', evidence, True)
                elif has_scan:
                    add_reason(entries, line, f'check "{name}" (nothing found locally)', [], False)
                else:
                    add_reason(entries, line, f'check "{name}" (keywords only)', [], False)


# -- 2. keys in settings.json

def token_matcher(kind, token, evidence):
    """Returns (label, regex, needs_hook_context, evidence)."""
    label = f"settings.json {kind} `{token}`"
    if kind == "env var":
        return label, re.compile(r"(?<![A-Z0-9_])" + re.escape(token) + r"(?![A-Z0-9_])"), False, evidence
    if re.search(r"[a-z][A-Z]", token):  # camelCase: statusLine, PreToolUse, outputStyle
        parts = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", token)
        rx = re.compile(r"\b" + "[ -]?".join(re.escape(p) for p in parts) + r"\b", re.I)
        return label, rx, False, evidence
    if kind == "hook event" and re.match(r"^[A-Z][a-z]+$", token):  # Stop, Notification
        return label, re.compile(r"\b" + re.escape(token) + r"\b"), True, evidence
    # a generic lowercase word (allow, env, model): only when quoted as code
    return label, re.compile(r"`" + re.escape(token) + r"`|\"" + re.escape(token) + r"\""), False, evidence


def settings_matchers(path, text, data):
    lines = text.splitlines()

    def where(token):
        needle = f'"{token}"'
        for i, ln in enumerate(lines, 1):
            if needle in ln:
                return [f"{short(path)}:{i}"]
        return [short(path)]

    out = []
    for key in data:
        out.append(token_matcher("key", key, where(key)))
    hooks = data.get("hooks")
    if isinstance(hooks, dict):
        for event in hooks:
            out.append(token_matcher("hook event", event, where(event)))
    perms = data.get("permissions")
    if isinstance(perms, dict):
        for key in perms:
            out.append(token_matcher("permissions key", key, where(key)))
        mode = perms.get("defaultMode")
        if isinstance(mode, str) and mode:
            out.append(token_matcher("permission mode", mode, where(mode)))
    env = data.get("env")
    if isinstance(env, dict):
        for name in env:
            out.append(token_matcher("env var", name, where(name)))
    return out


def run_settings_checks(cfg, lines, entries, notes, summary):
    paths = cfg.get("settings_files") or [os.path.join(claude_home(), "settings.json")]
    for p in paths:
        path = expand(p)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("top level must be an object")
        except (OSError, ValueError) as exc:
            notes.append(f"settings file {short(path)} not read: {exc}")
            continue
        matchers = settings_matchers(path, text, data)
        summary.append(f"settings {short(path)}: {len(matchers)} keys, hook events and env vars matched against the changelog")
        for line in lines:
            low = line.text.lower()
            for label, rx, need_hook, evidence in matchers:
                if rx.search(line.text) and (not need_hook or "hook" in low or "`" in line.text):
                    add_reason(entries, line, label, evidence, True)


# -- 3. flags of `claude -p` calls in script folders

CLAUDE_CMD_RE = re.compile(
    r"(?<![\w.$/-])(?:[\w.~${}/-]*/)?claude(?:-[A-Za-z0-9]+)*(?=[\"'\s,\]\)]|$)"
    r"|\$\{?[A-Za-z_]*CLAUDE[A-Za-z_]*\}?"
    r"|(?<![\w$])[A-Z_]*CLAUDE[A-Z_]*(?![\w])"
)
PRINT_RE = re.compile(r"(?<![\w-])(?:-p|--print)(?![\w-])")
FLAG_RE = re.compile(r"(?<![\w-])(--[A-Za-z][\w-]*)")
CONT_ENDINGS = ("\\", ",", "(", "[", "{", "+")
COMMENT_STARTS = ("#", "//", "*", "<!--", "/*")


def iter_script_files(dirs, limit=50000):
    seen, count = set(), 0
    for d in dirs:
        for root_path in sorted(glob.glob(expand(d))):
            for root, subdirs, files in os.walk(root_path):
                subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
                for name in sorted(files):
                    path = os.path.join(root, name)
                    if fnmatch.fnmatch(name, SKIP_FILE_GLOB):
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in SCRIPT_EXTS:
                        if ext != "":
                            continue
                        try:
                            with open(path, "rb") as f:
                                if f.read(2) != b"#!":
                                    continue
                        except OSError:
                            continue
                    real = os.path.realpath(path)
                    if real in seen:
                        continue
                    seen.add(real)
                    count += 1
                    if count > limit:
                        return
                    yield path


def logical_window(lines, i, col):
    parts = [lines[i][col:]]
    cur, j = lines[i].rstrip(), i
    while j + 1 < len(lines) and len(parts) < 12 and cur.endswith(CONT_ENDINGS):
        j += 1
        cur = lines[j].rstrip()
        parts.append(cur)
    window = " ".join(parts)
    return re.split(r"\s(?:&&|\|\||\|)\s", window, maxsplit=1)[0]


def find_claude_calls(dirs, watch):
    """Returns (calls, files scanned); each call is (path, line number, set of watched flags)."""
    calls, scanned = [], 0
    watch = set(watch)
    for path in iter_script_files(dirs):
        scanned += 1
        lines = read_lines(path, limit=1_000_000)
        seen_lines = set()
        for i, line in enumerate(lines):
            if line.lstrip().startswith(COMMENT_STARTS) or i in seen_lines:
                continue
            for m in CLAUDE_CMD_RE.finditer(line):
                window = logical_window(lines, i, m.end())
                # `-p` must come before any `;`, so `echo claude; mkdir -p x` is not a call
                if not PRINT_RE.search(window.split(";", 1)[0]):
                    continue
                flags = {f for f in FLAG_RE.findall(window) if f in watch}
                calls.append((short(path), i + 1, flags))
                seen_lines.add(i)
                break
    return calls, scanned


HEADLESS_RE = re.compile(r"`claude -p`|claude -p\b|--print\b|\bheadless\b|non-interactive|\bprint mode\b", re.I)


def run_claude_p_checks(cfg, lines, entries, notes, summary):
    dirs = cfg.get("script_dirs") or []
    if not dirs:
        summary.append("claude -p scan: no script_dirs in the config, skipped")
        return
    watch = cfg.get("watch_flags") or WATCH_FLAGS
    calls, scanned = find_claude_calls(dirs, watch)
    files_with_calls = {c[0] for c in calls}
    summary.append(f"claude -p scan: {plural(scanned, 'script file')} in {plural(len(dirs), 'folder')}, "
                   f"{plural(len(calls), 'call')} in {plural(len(files_with_calls), 'file')}")
    for d in dirs:
        if not glob.glob(expand(d)):
            notes.append(f"script folder {d} does not exist")
    if not calls:
        return
    by_flag = {}
    for path, n, flags in calls:
        for f in flags:
            by_flag.setdefault(f, []).append(f"{path}:{n}")
    all_calls = [f"{path}:{n}" for path, n, _ in calls]
    summary.append("claude -p call sites: " + fmt_evidence(all_calls, 30))
    if by_flag:
        summary.append("flags used by those calls: " + ", ".join(f"{f} ({len(v)})" for f, v in sorted(by_flag.items())))
    for line in lines:
        if HEADLESS_RE.search(line.text):
            add_reason(entries, line, f"scripts that call `claude -p` ({plural(len(calls), 'call')}, list under SCANNED)",
                       all_calls, True, cap=2)
        for flag, evidence in by_flag.items():
            if re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", line.text):
                add_reason(entries, line, f"scripts that call `claude -p` with `{flag}`", evidence, True, cap=6)


# -- 4. mods API names used by installed plugins' hooks modules

MODS_API_RE = re.compile(r"\$\.([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?")
CHANGELOG_API_RE = re.compile(r"\$\.[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
MODS_WORD_RE = re.compile(r"\bmods?\b|\bmod's\b|hooks module", re.I)


def installed_plugins(extra_globs=None):
    """Returns [(label, install path)] from installed_plugins.json plus optional extra plugin folders."""
    found, seen = [], set()
    path = os.path.join(claude_home(), "plugins", "installed_plugins.json")
    try:
        with open(path, encoding="utf-8") as f:
            plugins = json.load(f).get("plugins", {})
    except (OSError, ValueError, AttributeError):
        plugins = {}
    for key, installs in (plugins.items() if isinstance(plugins, dict) else []):
        if isinstance(installs, dict):
            installs = [installs]
        for inst in installs if isinstance(installs, list) else []:
            p = inst.get("installPath") if isinstance(inst, dict) else None
            if p and os.path.isdir(p) and p not in seen:
                seen.add(p)
                found.append((key, p))
    for g in extra_globs or []:
        for p in sorted(glob.glob(expand(g))):
            if os.path.isdir(p) and p not in seen:
                seen.add(p)
                found.append((os.path.basename(p), p))
    return found


def scan_mods(plugins):
    """Returns ({"$.ns.method" or "$.ns": ["plugin/file:line", ...]}, number of plugins with hooks modules)."""
    uses, n_mods = {}, 0
    for key, root in plugins:
        hooks_json = os.path.join(root, "hooks", "hooks.json")
        try:
            with open(hooks_json, encoding="utf-8") as f:
                modules = json.load(f).get("modules")
        except (OSError, ValueError, AttributeError):
            continue
        if not modules:
            continue
        n_mods += 1
        name = key.split("@")[0]
        for dirpath, subdirs, files in os.walk(os.path.join(root, "hooks")):
            subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
            for fn in sorted(files):
                if not fn.endswith(MODS_EXTS) or fn.endswith(".d.ts"):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                for n, text in enumerate(read_lines(full), 1):
                    for m in MODS_API_RE.finditer(text):
                        ns, method = m.group(1), m.group(2)
                        ev = f"{name}/{rel}:{n}"
                        uses.setdefault(f"$.{ns}", []).append(ev)
                        if method:
                            uses.setdefault(f"$.{ns}.{method}", []).append(ev)
    return uses, n_mods


def run_mods_checks(plugins, lines, entries, summary):
    uses, n_mods = scan_mods(plugins)
    names = sorted(k for k in uses if k.count(".") == 2)
    summary.append(f"mods: {plural(n_mods, 'installed plugin')} with hooks modules; {plural(len(names), 'distinct `$.x.y` API name')} in use")
    if not n_mods:
        return
    for line in lines:
        matched = False
        for tok in dict.fromkeys(CHANGELOG_API_RE.findall(line.text)):
            parts = tok.split(".")  # ["$", "process", "open"]
            if len(parts) == 2:  # a whole namespace, such as `$.store`
                evidence = uses.get(tok, [])
            else:
                evidence = uses.get(".".join(parts[:3]), [])
            if evidence:
                matched = True
                add_reason(entries, line, f"mods API `{tok}` used by installed mods", sorted(set(evidence)), True, cap=6)
            elif len(parts) > 2 and uses.get(".".join(parts[:2])):
                matched = True
                ours = sorted(k for k in names if k.startswith(".".join(parts[:2]) + "."))
                add_reason(entries, line, f"mods API `{tok}` is not used here, but its namespace is (we use {', '.join(ours)})", [], False)
        if not matched and MODS_WORD_RE.search(line.text):
            add_reason(entries, line, f"mods (general mention; {n_mods} mods installed)", [], False)


# -- 5. plugins with a bin/ folder

BIN_RE = re.compile(r"(?<![\w.-])bin/")


def plugins_with_bin(plugins):
    out = []
    for key, root in plugins:
        b = os.path.join(root, "bin")
        if os.path.isdir(b):
            try:
                n = len([f for f in os.listdir(b) if not f.startswith(".")])
            except OSError:
                n = 0
            if n:
                out.append(f"{key} ({n} file{'s' if n != 1 else ''})")
    return out


def run_bin_checks(plugins, lines, entries, summary):
    with_bin = plugins_with_bin(plugins)
    summary.append(f"plugins: {len(plugins)} installed, {len(with_bin)} with a bin/ folder")
    for line in lines:
        if BIN_RE.search(line.text):
            if with_bin:
                add_reason(entries, line, "installed plugins with a bin/ folder", with_bin, True, cap=40)
            else:
                add_reason(entries, line, "plugin bin/ folders (no installed plugin has one)", [], False)


# ---------------------------------------------------------------------------- sandbox test

DEBUG_LINE = re.compile(r"^\S+\s+\[(ERROR|WARN)\]\s+(.*)$")
MOD_LOADED = re.compile(r"hooks module (\S+) loaded")


def parse_debug(text):
    """Counts [ERROR] and [WARN] lines (event-loop-stall warnings are machine load, left out)
    and lists the hooks modules that loaded."""
    result = {"ERROR": [], "WARN": [], "mods": set()}
    for raw in text.splitlines():
        m = DEBUG_LINE.match(raw)
        if m and "event-loop-stall" not in raw:
            result[m.group(1)].append(m.group(2))
        mod = MOD_LOADED.search(raw)
        if mod:
            result["mods"].add(mod.group(1))
    return result


UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")


def normalize_message(msg):
    """Makes two runs comparable: ids and numbers that change on every run are masked."""
    msg = UUID_RE.sub("UUID", msg)
    return re.sub(r"\d+", "N", msg)[:160]


def compare_debug(old, new):
    lines = [f"errors {len(old['ERROR'])} -> {len(new['ERROR'])}, warnings {len(old['WARN'])} -> {len(new['WARN'])}, "
             f"hooks modules loaded {len(old['mods'])} -> {len(new['mods'])}"]
    for level in ("ERROR", "WARN"):
        old_set = {normalize_message(m) for m in old[level]}
        new_set = {normalize_message(m) for m in new[level]}
        for label, diff in (("only in the new version", new_set - old_set), ("only in the installed version", old_set - new_set)):
            for msg in sorted(diff)[:5]:
                lines.append(f"  [{level}] {label}: {msg}")
    for label, diff in (("only in the new version", new["mods"] - old["mods"]), ("only in the installed version", old["mods"] - new["mods"])):
        if diff:
            lines.append(f"  mods {label}: {', '.join(sorted(diff))}")
    return lines


def find_native_binary(tmp):
    for pattern in ("claude", "claude.exe"):
        hits = sorted(glob.glob(os.path.join(tmp, "node_modules", "@anthropic-ai", "claude-code-*", pattern)))
        if hits:
            return hits[0]
    return None


def find_wrapper(tmp):
    for name in ("claude", "claude.cmd"):
        p = os.path.join(tmp, "node_modules", ".bin", name)
        if os.path.exists(p):
            return p
    return None


def sandbox_test(installed_exe, target, max_load, force=False, keep=False):
    out = []
    try:
        load = os.getloadavg()[0]
    except (AttributeError, OSError):
        load = None
    if load is not None and load > max_load and not force:
        out.append(f"SKIPPED: load average is {load:.1f}, above {max_load:g}; run again when the machine is quiet (or pass --force)")
        return out
    npm = shutil.which("npm")
    if not npm:
        out.append("SKIPPED: npm not found")
        return out
    tmp = tempfile.mkdtemp(prefix="claude-update-check-")
    env = dict(os.environ, DISABLE_AUTOUPDATER="1")
    run_dir = "/private/tmp" if sys.platform == "darwin" and os.path.isdir("/private/tmp") else tmp
    try:
        rc, o, e = run([npm, "i", "--no-audit", "--no-fund", f"{NPM_PACKAGE}@{target}"], cwd=tmp, timeout=600, env=env)
        if rc != 0:
            out.append(f"FAIL: npm install {target}: {last_line(e or o)}")
            return out
        out.append(f"ok: installed {target} in a temporary folder (the installed Claude Code is untouched)")
        exe = find_wrapper(tmp) or find_native_binary(tmp)
        if not exe:
            out.append("FAIL: no claude binary in the temporary install")
            return out
        rc, o, e = run([exe, "--version"], cwd=tmp, timeout=60, env=env)
        if "native binary not installed" in (o + e):
            node = shutil.which("node")
            installer = os.path.join(tmp, "node_modules", NPM_PACKAGE, "install.cjs")
            if node and os.path.isfile(installer):
                run([node, installer], cwd=tmp, timeout=300, env=env)
                out.append("ok: ran install.cjs (the native binary had not been installed by npm)")
            rc, o, e = run([exe, "--version"], cwd=tmp, timeout=60, env=env)
        m = re.search(r"(\d+\.\d+\.\d+)", o)
        if rc != 0 or not m:
            out.append(f"FAIL: `--version` of the new binary: {last_line(e or o)}")
            return out
        out.append(("ok" if m.group(1) == target else "FAIL") + f": new binary says {m.group(1)} (target {target})")
        native = find_native_binary(tmp)
        if native:
            exe = native
        if sys.platform == "darwin" and native:
            rc1, _, e1 = run(["codesign", "--verify", "--strict", native], timeout=60)
            _, o2, e2 = run(["codesign", "-dv", "--verbose=2", native], timeout=60)
            team = re.search(r"TeamIdentifier=(\S+)", o2 + e2)
            good = rc1 == 0 and team is not None and team.group(1) == ANTHROPIC_TEAM_ID
            out.append(f"{'ok' if good else 'FAIL'}: codesign verify rc={rc1}, TeamIdentifier={team.group(1) if team else 'none'} "
                       f"(expected {ANTHROPIC_TEAM_ID})")
        else:
            out.append("skip: codesign check (macOS only)")
        locked = ["-p", "--model", "haiku", "--setting-sources", "", "--strict-mcp-config", "--tools", "",
                  "--no-session-persistence", "--", "Reply only: ok"]
        rc, o, e = run([exe] + locked, cwd=tmp, timeout=240, env=env)
        out.append(f"{'ok' if rc == 0 and 'ok' in o.lower() else 'FAIL'}: locked call (no settings, no MCP, no tools) rc={rc}: {last_line(o or e)}")
        logs = {}
        for label, binary in (("installed", installed_exe), ("new", exe)):
            debug_file = os.path.join(tmp, f"debug-{label}.txt")
            rc, o, e = run([binary, "-p", "--model", "haiku", "--no-session-persistence", "--debug-file", debug_file,
                            "--", "Reply only: ok"], cwd=run_dir, timeout=300, env=env)
            try:
                with open(debug_file, encoding="utf-8", errors="replace") as f:
                    logs[label] = parse_debug(f.read())
            except OSError:
                logs[label] = None
            out.append(f"{'ok' if rc == 0 else 'FAIL'}: full-settings call with the {label} version rc={rc}: {last_line(o or e)}")
        if logs.get("installed") and logs.get("new"):
            out.append("debug log, installed -> new:")
            out += ["  " + ln for ln in compare_debug(logs["installed"], logs["new"])]
        else:
            out.append("FAIL: a debug log is missing, cannot compare")
        return out
    finally:
        if keep:
            out.append(f"kept the temporary folder: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------- report

def clip(text, n):
    text = re.sub(r"\s+", " ", text)
    return text if len(text) <= n else text[: n - 1] + "…"


def answer_headings(h):
    """Four answer headings. A config with the three headings of 0.1.0 gets the default third one inserted."""
    if not isinstance(h, list) or not all(isinstance(x, str) and x.strip() for x in h):
        return list(DEFAULT_HEADINGS)
    if len(h) == 4:
        return list(h)
    if len(h) == 3:
        return [h[0], h[1], DEFAULT_HEADINGS[2], h[2]]
    return list(DEFAULT_HEADINGS)


def render(ctx):
    out = []
    add = out.append
    add(f"CLAUDE CODE UPDATE CHECK (claude-update-check {TOOL_VERSION})")
    add(f"installed: {ctx['installed'] or 'unknown'} ({short(ctx['exe'])})")
    tags = ctx["tags"]
    add("npm dist-tags: " + (" | ".join(f"{k} {v}" for k, v in sorted(tags.items())) if tags else "not read"))
    add(f"target: {ctx['target']} ({ctx['target_label']})")
    sections = ctx["sections"]
    if not sections:
        add("changelog: nothing between the installed version and the target")
    else:
        vers = [s.version for s in sections]
        add(f"changelog: {plural(len(vers), 'version')} ({vers[-1]} .. {vers[0]}), {ctx['total']} lines: "
            f"{ctx['n_ignored']} other IDE/OS ignored, {ctx['n_strong']} local hits, {ctx['n_weak']} weak, {ctx['n_rest']} unrelated")
    add("")
    strong = [e for e in ctx["entries"] if e.strong]
    weak = [e for e in ctx["entries"] if not e.strong]
    add(f"== LOCAL HITS ({len(strong)}): the changelog line, then where this machine uses it ==")
    if not strong:
        add("none")
    for e in strong[: ctx["max_hits"]]:
        add(f"[{e.line.version}] {clip(e.line.text, 420)}")
        for r in e.reasons:
            if r["strong"]:
                add(f"    - {r['label']}: {fmt_evidence(r['evidence'], r['cap'])}")
            else:
                add(f"    - {r['label']}")
    if len(strong) > ctx["max_hits"]:
        add(f"(+{len(strong) - ctx['max_hits']} more local hits not shown; raise --max-hits)")
    add("")
    add(f"== WEAK ({len(weak)}): mentions a topic we care about, no local file evidence ==")
    if not weak:
        add("none")
    for e in weak[: ctx["max_hits"]]:
        labels = "; ".join(r["label"] for r in e.reasons)
        add(f"[{e.line.version}] {clip(e.line.text, 200)}  <{labels}>")
    if len(weak) > ctx["max_hits"]:
        add(f"(+{len(weak) - ctx['max_hits']} more weak lines not shown)")
    add("")
    rest = ctx.get("rest") or []
    add(f"== OTHER LINES ({len(rest)}): no local match; pick the ones worth knowing for this user ==")
    if not rest:
        add("none")
    for ln in rest:
        add(f"[{ln.version}] {clip(ln.text, 300)}")
    add("")
    add("== SCANNED ==")
    for s in ctx["summary"]:
        add(f"- {s}")
    for n in ctx["notes"]:
        add(f"- NOTE: {n}")
    add("")
    add("== SANDBOX TEST ==")
    if ctx["test_out"] is None:
        add("not run (pass --test to install the target in a temporary folder and compare a headless run)")
    else:
        out += ctx["test_out"]
    add("")
    add("== HOW TO ANSWER ==")
    answer = ctx["cfg"].get("answer") if isinstance(ctx["cfg"].get("answer"), dict) else {}
    language = answer.get("language") or "the language the user wrote in"
    headings = answer_headings(answer.get("headings"))
    add(f"Language: {language}")
    add(f"Four groups, in this order: 1) {headings[0]}  2) {headings[1]}  3) {headings[2]} (from OTHER LINES: only what this user would use)  "
        f"4) {headings[3]} (one line with the count, no list)")
    add("Then: what was not tested and why.")
    upd = ctx["cfg"].get("update_command")
    add(f"Update command (only offer it; run it only after the user says yes): {upd}" if upd
        else "Update command: none configured (ask how the user updates; never update on your own)")
    return "\n".join(out)


# ---------------------------------------------------------------------------- main

def parse_args(argv):
    p = argparse.ArgumentParser(prog="update_check.py", description="What changed in Claude Code, and what it touches here.")
    p.add_argument("--target", help="version to check up to: X.Y.Z, latest, stable or next (default: latest)")
    p.add_argument("--installed", help="installed version (default: ask the configured binary)")
    p.add_argument("--config", default=DEFAULT_CONFIG, help=f"config file (default {DEFAULT_CONFIG})")
    p.add_argument("--changelog", help="read CHANGELOG.md from this file instead of downloading it")
    p.add_argument("--skip-npm", action="store_true", help="do not ask npm for the dist-tags")
    p.add_argument("--test", action="store_true", help="install the target in a temp folder and compare a headless run")
    p.add_argument("--max-load", type=float, help=f"--test is skipped above this load average (default {DEFAULT_MAX_LOAD:g})")
    p.add_argument("--force", action="store_true", help="run --test whatever the load is")
    p.add_argument("--keep", action="store_true", help="keep the --test temp folder")
    p.add_argument("--max-hits", type=int, default=60, help="most lines shown per list (default 60)")
    p.add_argument("--no-ignore", action="store_true", help="also match lines for other IDEs and operating systems")
    return p.parse_args(argv)


def resolve_target(arg, tags):
    if arg in (None, "latest", "stable", "next"):
        name = arg or "latest"
        return tags.get(name), name
    if re.match(r"^\d+\.\d+\.\d+$", arg):
        return arg, "requested"
    return None, arg


def main(argv=None):
    args = parse_args(argv)
    cfg, cfg_note = load_config(args.config)
    notes = [cfg_note] if cfg_note else []
    summary = []

    installed_exe = expand(str(cfg.get("claude_binary") or "claude"))
    if args.installed:
        installed = args.installed
        exe = installed_exe
    else:
        installed, exe = detect_installed(installed_exe, notes)
    tags = {} if args.skip_npm else npm_dist_tags(notes)

    target, target_label = resolve_target(args.target, tags)
    text = None
    if args.changelog:
        try:
            with open(expand(args.changelog), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as exc:
            notes.append(f"cannot read {args.changelog}: {exc}")
    else:
        text = fetch_changelog(notes)
    sections_all = parse_changelog(text) if text else []
    if target is None and sections_all:
        target, target_label = sections_all[0].version, "newest in the changelog"

    ctx = {"cfg": cfg, "installed": installed, "exe": exe, "tags": tags, "target": target or "unknown",
           "target_label": target_label, "sections": [], "entries": [], "summary": summary, "notes": notes,
           "test_out": None, "max_hits": args.max_hits, "total": 0, "n_ignored": 0, "n_strong": 0, "n_weak": 0, "n_rest": 0}

    if not installed or not target or not text:
        print(render(ctx))
        print("\nERROR: need the installed version, the target and the changelog; see the notes above.", file=sys.stderr)
        return 2

    if version_key(target) <= version_key(installed):
        notes.append(f"the installed version {installed} is already at or above the target {target}: nothing to compare")
        print(render(ctx))
        return 0
    if not any(s.version == target for s in sections_all):
        notes.append(f"{target} is not in the changelog yet; showing up to {sections_all[0].version}")

    sections = select_sections(sections_all, installed, target)
    prefixes = ignore_prefixes(cfg, args.no_ignore)
    all_lines = [ln for s in sections for ln in s.lines]
    lines = [ln for ln in all_lines if not any(ln.text.startswith(p) for p in prefixes)]
    entries = {}

    plugins = installed_plugins(cfg.get("plugin_dirs"))
    run_user_checks(cfg, lines, entries, notes, summary)
    run_settings_checks(cfg, lines, entries, notes, summary)
    run_claude_p_checks(cfg, lines, entries, notes, summary)
    run_mods_checks(plugins, lines, entries, summary)
    run_bin_checks(plugins, lines, entries, summary)

    order = {ln.key: i for i, ln in enumerate(all_lines)}
    listed = sorted(entries.values(), key=lambda e: order[e.line.key])
    ctx.update(sections=sections, entries=listed, total=len(all_lines), n_ignored=len(all_lines) - len(lines),
               n_strong=sum(1 for e in listed if e.strong), n_weak=sum(1 for e in listed if not e.strong))
    ctx["n_rest"] = len(lines) - len(listed)
    matched = {e.line.key for e in listed}
    ctx["rest"] = [ln for ln in lines if ln.key not in matched]

    if args.test:
        max_load = args.max_load if args.max_load is not None else float(cfg.get("test_max_load") or DEFAULT_MAX_LOAD)
        ctx["test_out"] = sandbox_test(exe, target, max_load, force=args.force, keep=args.keep)

    print(render(ctx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
