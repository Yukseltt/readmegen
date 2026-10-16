#!/usr/bin/env python3
"""readme_facts: collect README facts from a repository and audit a README against the code.

Standard library only, Python 3.8+, macOS / Linux / Windows.

Read-only: nothing is written inside the repository. Secrets are never read: of the
`.env` family only example files (`.env.example`, `.env.sample`, ...) are opened, and
only their variable names are used.

Subcommands:
  facts   <repo>                      repository facts as JSON
  audit   <repo> [--readme F] [--json] [--run-help]
                                      check every README claim against the code
  sandbox <repo>                      copy the published files to a temp directory

Exit codes of `audit`: 0 CLEAN, 1 WARN, 2 BLOCK, 3 usage or runtime error.
"""

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache",
             ".ruff_cache", ".tox", "dist", "build", ".next", ".idea", ".vscode", "target", "coverage"}
MAX_TEXT_BYTES = 2000000
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".rb", ".php", ".java",
            ".kt", ".cs", ".sh", ".bash", ".zsh", ".ps1", ".swift", ".ex", ".exs"}
LANG_BY_EXT = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
               ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust",
               ".rb": "Ruby", ".php": "PHP", ".java": "Java", ".kt": "Kotlin", ".cs": "C#", ".swift": "Swift",
               ".c": "C", ".h": "C", ".cpp": "C++", ".hpp": "C++", ".sh": "Shell", ".ps1": "PowerShell",
               ".ex": "Elixir", ".exs": "Elixir"}
ENV_EXAMPLE_NAMES = {".env.example", ".env.sample", ".env.template", ".env.dist", ".env.defaults",
                     "example.env", "sample.env", "env.example", ".env.local.example"}
README_NAMES = ("README.md", "README.markdown", "README.rst", "README.txt", "README")

OK, WRONG, MISSING, UNVERIFIED, STYLE, NOTE, INFO = "ok", "wrong", "missing", "unverified", "style", "note", "info"

# Shell control words that start a segment but are not commands
SHELL_KEYWORDS = {"for", "foreach", "do", "done", "while", "until", "if", "then", "else", "elif", "fi",
                  "case", "esac", "in", "select", "function", "{", "}", "(", ")", "}else{", "end"}

# Variables that configure the interpreter, shell or toolchain rather than the project
RUNTIME_ENV = re.compile(
    r"^(?:PYTHON[A-Z_]*|PIP_[A-Z_]+|VIRTUAL_ENV|NODE_[A-Z_]+|NPM_CONFIG_[A-Z_]+|PATH|HOME|USERPROFILE|LANG|LC_[A-Z]+|"
    r"TERM|TZ|CI|FORCE_COLOR|NO_COLOR|GIT_[A-Z_]+|DOCKER_[A-Z_]+|UV_[A-Z_]+|POETRY_[A-Z_]+)$"
)
COUNTED = (MISSING, WRONG, UNVERIFIED)

# Environment variable references: (regex, required-when-matched).
ENV_PATTERNS = [
    (r"os\.environ\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]", True),
    (r"(?:os\.)?environ\.get\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", False),
    (r"(?:os\.)?getenv\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", False),
    (r"environ\.setdefault\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", False),
    (r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)", False),
    (r"process\.env\[\s*['\"`]([A-Za-z_][A-Za-z0-9_]*)['\"`]\s*\]", False),
    (r"import\.meta\.env\.([A-Za-z_][A-Za-z0-9_]*)", False),
    (r"Deno\.env\.get\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", False),
    (r"os\.(?:Getenv|LookupEnv)\(\s*\"([A-Za-z_][A-Za-z0-9_]*)\"", False),
    (r"env::var(?:_os)?\(\s*\"([A-Za-z_][A-Za-z0-9_]*)\"", False),
    (r"ENV\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]", False),
    (r"ENV\.fetch\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", False),
    (r"System\.getenv\(\s*\"([A-Za-z_][A-Za-z0-9_]*)\"", False),
    (r"GetEnvironmentVariable\(\s*\"([A-Za-z_][A-Za-z0-9_]*)\"", False),
    (r"\$_ENV\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", False),
    (r"\$\{([A-Z][A-Z0-9_]*)(?::?[-?=+])", False),  # shell ${VAR:-default}
    (r"\$env:([A-Za-z_][A-Za-z0-9_]*)", False),     # PowerShell
]
LITERAL = r"(\"[^\"\n]*\"|'[^'\n]*'|-?\d+(?:\.\d+)?|None|True|False)"
ENV_DEFAULTS = [
    r"environ\.get\(\s*['\"](\w+)['\"]\s*,\s*" + LITERAL + r"\s*\)",
    r"environ\.get\(\s*['\"](\w+)['\"]\s*\)\s*or\s*" + LITERAL,
    r"getenv\(\s*['\"](\w+)['\"]\s*,\s*" + LITERAL + r"\s*\)",
    r"getenv\(\s*['\"](\w+)['\"]\s*\)\s*or\s*" + LITERAL,
    r"process\.env\.(\w+)\s*(?:\|\||\?\?)\s*" + LITERAL,
]
ENV_DYNAMIC = [
    r"(?:environ\.get|environ\[|getenv)\(?\s*f['\"]([A-Za-z_][A-Za-z0-9_]*)\{",
    r"process\.env\[\s*`([A-Za-z_][A-Za-z0-9_]*)\$\{",
]
SHELL_NOISE_VARS = {"HOME", "PATH", "PWD", "USER", "SHELL", "TMPDIR", "TEMP", "TMP", "USERPROFILE",
                    "APPDATA", "LOCALAPPDATA", "PROGRAMFILES"}

LICENSES = [
    ("AGPL-3.0", [r"GNU AFFERO GENERAL PUBLIC LICENSE"]),
    ("LGPL-3.0", [r"GNU LESSER GENERAL PUBLIC LICENSE", r"Version 3"]),
    ("LGPL-2.1", [r"GNU LESSER GENERAL PUBLIC LICENSE", r"Version 2\.1"]),
    ("GPL-3.0", [r"GNU GENERAL PUBLIC LICENSE", r"Version 3"]),
    ("GPL-2.0", [r"GNU GENERAL PUBLIC LICENSE", r"Version 2"]),
    ("Apache-2.0", [r"Apache License", r"Version 2\.0"]),
    ("MPL-2.0", [r"Mozilla Public License", r"2\.0"]),
    ("BSD-3-Clause", [r"Redistribution and use", r"(?i)neither the name"]),
    ("BSD-2-Clause", [r"Redistribution and use in source and binary forms"]),
    ("MIT", [r"Permission is hereby granted, free of charge"]),
    ("ISC", [r"Permission to use, copy, modify, and(?:/or)? distribute this software"]),
    ("Unlicense", [r"This is free and unencumbered software released into the public domain"]),
    ("CC0-1.0", [r"CC0 1\.0"]),
]
LICENSE_WORDS = [  # how a README names a license
    ("AGPL-3.0", r"\bAGPL"), ("LGPL", r"\bLGPL"), ("GPL", r"\bGPL|GNU General Public"),
    ("Apache-2.0", r"\bApache"), ("MPL-2.0", r"\bMPL\b|Mozilla Public"), ("BSD", r"\bBSD"),
    ("MIT", r"\bMIT\b"), ("ISC", r"\bISC\b"), ("Unlicense", r"\bUnlicense\b"), ("CC0-1.0", r"\bCC0\b"),
]

SECTION_WORDS = {
    "install": ["install", "installation", "setup", "set up", "getting started", "quick start", "quickstart",
                "kurulum", "hızlı başlangıç", "başlangıç"],
    "usage": ["usage", "how to use", "example", "examples", "running", "run", "commands", "cli",
              "kullanım", "örnek", "çalıştırma"],
    "configuration": ["configuration", "config", "environment", "env", "settings", "options",
                      "yapılandırma", "ayarlar", "ortam değişkenleri"],
    "tests": ["test", "tests", "testing", "testler"],
    "license": ["license", "licence", "lisans"],
}

SHELL_LANGS = {"bash", "sh", "shell", "zsh", "fish", "console", "shell-session", "sh-session", "terminal",
               "powershell", "ps1", "pwsh", "ps", "cmd", "bat", "batch", "bash session"}
POWERSHELL_LANGS = {"powershell", "ps1", "pwsh", "ps", "cmd", "bat", "batch"}
TEXT_LANGS = {"", "text", "txt", "plain", "plaintext", "tree"}
PYTHON_BIN = re.compile(r"^(?:python(?:\d+(?:\.\d+)?)?|py)(?:\.exe)?$")
VENV_PYTHON = re.compile(r"(?:^|/)(\.?venv|env)/(?:bin|Scripts)/python(?:\d+(?:\.\d+)?)?(?:\.exe)?$")
STDLIB_MODULES = {"venv", "pip", "unittest", "ensurepip", "doctest", "pydoc", "zipapp", "compileall",
                  "http.server", "json.tool", "timeit", "cProfile", "pdb", "site", "trace", "py_compile"}
COMMON_TOOLS = {"git", "docker", "curl", "wget", "echo", "printf", "export", "set", "setx", "mkdir", "ls",
                "dir", "cat", "type", "open", "start", "brew", "apt", "apt-get", "dnf", "yum", "pacman",
                "choco", "winget", "scoop", "chmod", "chown", "rm", "del", "touch", "which", "where",
                "code", "claude", "gh", "ssh", "tar", "unzip", "pwd", "clear", "deactivate", "conda",
                "pipx", "uv", "poetry", "pyenv", "nvm", "corepack", "Set-ExecutionPolicy", "Get-Content"}
NEWER_STDLIB = {"tomllib": (3, 11), "zoneinfo": (3, 9), "graphlib": (3, 9)}
PLACEHOLDER = re.compile(r"<[^>]+>|\{[^}]*\}|\.\.\.|\byour[_\-]|YOUR_|\bpath/to\b|\bmy[-_]?(?:app|project|repo)\b")


# ---------------------------------------------------------------- repository access

def git(root, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        out = subprocess.run(["git", "-C", root] + list(args), capture_output=True, check=False, env=env)
    except OSError:
        return None
    if out.returncode != 0:
        return None
    return out.stdout.decode("utf-8", errors="replace")


def in_comment(text, pos, ext):
    start = text.rfind("\n", 0, pos) + 1
    before = text[start:pos]
    if ext in (".py", ".sh", ".bash", ".zsh", ".ps1", ".rb", "") and "#" in before:
        return True
    return ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".cs", ".swift", ".php") \
        and re.search(r"(^|\s)//", before) is not None


def is_test_path(rel):
    parts = rel.lower().split("/")
    name = parts[-1]
    return (any(p in ("tests", "test", "__tests__", "spec", "specs", "testdata", "fixtures") for p in parts[:-1])
            or name.startswith("test_") or re.search(r"(_test\.\w+|\.(test|spec)\.\w+)$", name) is not None
            or name == "conftest.py")


class Repo:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.name = os.path.basename(self.root.rstrip("/\\"))
        self.files, self.is_git = self._list_files()
        self.fileset = set(self.files)
        self.dirset = {""}
        for rel in self.files:
            parts = rel.split("/")
            for i in range(1, len(parts)):
                self.dirset.add("/".join(parts[:i]))
        self.by_base = {}
        for rel in self.files:
            self.by_base.setdefault(rel.rsplit("/", 1)[-1], []).append(rel)
        self._text = {}

    def _list_files(self):
        out = git(self.root, "ls-files", "-co", "--exclude-standard", "-z")
        if out is not None:
            files = sorted({f for f in out.split("\0") if f and os.path.lexists(os.path.join(self.root, f))})
            return files, True
        files = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in filenames:
                files.append(os.path.relpath(os.path.join(dirpath, name), self.root).replace("\\", "/"))
        return sorted(files), False

    def exists(self, rel):
        rel = rel.strip("/")
        return rel in self.fileset or rel in self.dirset

    def is_dir(self, rel):
        return rel.strip("/") in self.dirset

    def on_disk_only(self, rel):
        """Present locally but not published (git-ignored)."""
        return not self.exists(rel) and os.path.exists(os.path.join(self.root, rel))

    def text(self, rel):
        if rel in self._text:
            return self._text[rel]
        path = os.path.join(self.root, rel)
        data = None
        try:
            if os.path.isfile(path) and os.path.getsize(path) <= MAX_TEXT_BYTES:
                with open(path, "rb") as fh:
                    raw = fh.read()
                if b"\0" not in raw[:8192]:
                    data = raw.decode("utf-8", errors="replace")
        except OSError:
            data = None
        self._text[rel] = data
        return data

    def remote(self):
        if not self.is_git:
            return None
        out = git(self.root, "remote", "get-url", "origin")
        return out.strip() if out else None

    def check_ignored(self, rel):
        if not self.is_git:
            return False
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        try:
            out = subprocess.run(["git", "-C", self.root, "check-ignore", "-q", "--no-index", rel],
                                 capture_output=True, check=False, env=env)
        except OSError:
            return False
        return out.returncode == 0


# ---------------------------------------------------------------- manifest parsing

def parse_toml(text):
    """tomllib when available (3.11+), otherwise a small parser for the keys this tool needs."""
    try:
        import tomllib  # noqa: F401
        try:
            return tomllib.loads(text)
        except Exception:
            pass
    except ImportError:
        pass
    data = {}
    table = data
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = strip_comment(lines[i]).strip()
        i += 1
        if not line:
            continue
        m = re.match(r"^\[\[?([^\]]+)\]\]?$", line)
        if m:
            table = data
            for part in [p.strip().strip('"') for p in m.group(1).split(".")]:
                table = table.setdefault(part, {})
            continue
        m = re.match(r"^([\w\-\"]+)\s*=\s*(.*)$", line)
        if not m:
            continue
        key, value = m.group(1).strip('"'), m.group(2).strip()
        if value.startswith("[") and value.count("[") > value.count("]"):
            while i < len(lines) and value.count("[") > value.count("]"):
                value += " " + lines[i].split("#", 1)[0].strip()
                i += 1
        table[key] = _toml_value(value)
    return data


def _toml_value(value):
    if value.startswith(("'", '"')):
        m = re.match(r"^(['\"])(.*?)\1", value)
        return m.group(2) if m else value.strip("'\"")
    if value.startswith("["):
        return re.findall(r"['\"]([^'\"]*)['\"]", value)
    if value.startswith("{"):
        return dict(re.findall(r"([\w\-]+)\s*=\s*['\"]([^'\"]*)['\"]", value))
    if value in ("true", "false"):
        return value == "true"
    return value


def min_version(spec):
    """'>=3.8,<4' -> '3.8'; '^20' or '>=20.0.0' -> '20'."""
    if not spec:
        return None
    m = re.search(r"(?:>=|\^|~=|~|>|==)?\s*v?(\d+(?:\.\d+)?)", str(spec))
    return m.group(1) if m else None


def requirement_names(text):
    names = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http")):
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._\-]*)", line)
        if m:
            names.append(m.group(1).lower().replace("_", "-"))
    return names


def detect_license(text):
    if not text:
        return None
    for spdx, needles in LICENSES:
        if all(re.search(n, text) for n in needles):
            return spdx
    return "unknown"


def license_from_words(text):
    for spdx, pattern in LICENSE_WORDS:
        if re.search(pattern, text):
            return spdx
    return None


def same_license(a, b):
    if not a or not b:
        return False
    a, b = a.upper(), b.upper()
    return a == b or a.startswith(b) or b.startswith(a)


def cli_info(text):
    """argparse / click flags and subcommands of one Python file."""
    info = {"framework": None, "flags": set(), "subcommands": set(), "positionals": []}
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            attr = node.func.attr
            strings = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
            if attr == "add_argument":
                info["framework"] = info["framework"] or "argparse"
                for s in strings:
                    if s.startswith("-"):
                        info["flags"].add(s)
                    else:
                        info["positionals"].append(s)
            elif attr == "add_parser" and strings:
                info["subcommands"].add(strings[0])
                for kw in node.keywords:
                    if kw.arg == "aliases" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        info["subcommands"].update(e.value for e in kw.value.elts if isinstance(e, ast.Constant))
            elif owner == "click" and attr in ("option", "argument"):
                info["framework"] = "click"
                for s in strings:
                    for part in s.split("/"):
                        if part.strip().startswith("-"):
                            info["flags"].add(part.strip())
            elif attr == "command" and strings and owner != "click":
                info["subcommands"].add(strings[0])
    else:
        for m in re.finditer(r"add_argument\(([^)]*)\)", text):
            info["framework"] = "argparse"
            info["flags"].update(re.findall(r"['\"](-{1,2}[\w\-]+)['\"]", m.group(1)))
        info["subcommands"].update(re.findall(r"add_parser\(\s*['\"]([\w\-]+)['\"]", text))
    if info["framework"] is None:
        return None
    if info["framework"] in ("argparse", "click"):
        info["flags"].update({"-h", "--help"})
    return info


# ---------------------------------------------------------------- facts

def collect_facts(repo):
    facts = {"root_name": repo.name, "is_git": repo.is_git, "files": len(repo.files), "languages": {},
             "manifests": [], "python": {}, "node": {}, "entry_points": [], "cli": {}, "web_apps": [],
             "scripts": {}, "make_targets": [], "docker": {}, "env": {}, "env_examples": {},
             "license": {}, "tests": {}, "ci": {}, "platform_hints": [], "skills": [], "dependencies": [],
             "remote": None}
    counts = {}
    for rel in repo.files:
        ext = os.path.splitext(rel)[1].lower()
        lang = LANG_BY_EXT.get(ext)
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    facts["languages"] = dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    known = {"pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "poetry.lock",
             "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Dockerfile",
             "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "Makefile",
             "go.mod", "Cargo.toml", "Gemfile", "pom.xml", "build.gradle", "tox.ini", "pytest.ini",
             "noxfile.py", ".nvmrc", ".python-version", "runtime.txt", ".tool-versions", "render.yaml",
             "vercel.json", "Procfile", "environment.yml"}
    for rel in repo.files:
        base = rel.rsplit("/", 1)[-1]
        if (base in known or re.match(r"requirements[\w\-.]*\.txt$", base)) and rel.count("/") <= 2:
            facts["manifests"].append(rel)

    deps = set()
    py = facts["python"]
    node = facts["node"]
    for rel in facts["manifests"]:
        base = rel.rsplit("/", 1)[-1]
        text = repo.text(rel) or ""
        if base == "pyproject.toml":
            data = parse_toml(text)
            project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
            poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
            py["name"] = project.get("name") or poetry.get("name")
            if project.get("requires-python"):
                py["requires_python"] = project["requires-python"]
                py["min_declared"] = min_version(project["requires-python"])
            if isinstance(poetry.get("dependencies"), dict) and poetry["dependencies"].get("python"):
                py.setdefault("min_declared", min_version(poetry["dependencies"]["python"]))
            scripts = project.get("scripts") or poetry.get("scripts") or {}
            if isinstance(scripts, dict):
                for name, target in scripts.items():
                    facts["entry_points"].append({"kind": "console_script", "name": name, "target": target})
            lic = project.get("license")
            if isinstance(lic, dict):
                lic = lic.get("text") or lic.get("file")
            if lic:
                facts["license"]["pyproject"] = lic
            for d in project.get("dependencies", []) or []:
                deps.update(requirement_names(d))
            opt = project.get("optional-dependencies", {})
            if isinstance(opt, dict):
                for group in opt.values():
                    for d in group or []:
                        deps.update(requirement_names(d))
            if isinstance(poetry.get("dependencies"), dict):
                deps.update(k.lower() for k in poetry["dependencies"])
            tool = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
            if "pytest" in tool:
                facts["tests"]["pytest_config"] = rel
        elif base == "setup.py" or base == "setup.cfg":
            m = re.search(r"python_requires\s*[=:]\s*['\"]?([^'\"\n,]+)", text)
            if m:
                py["requires_python"] = m.group(1).strip()
                py["min_declared"] = min_version(m.group(1))
            for name, target in re.findall(r"['\"]?([\w\-]+)\s*=\s*([\w.]+:[\w.]+)['\"]?", text):
                facts["entry_points"].append({"kind": "console_script", "name": name, "target": target})
            if base == "setup.cfg" and "[tool:pytest]" in text:
                facts["tests"]["pytest_config"] = rel
        elif base.startswith("requirements") and base.endswith(".txt"):
            deps.update(requirement_names(text))
        elif base == "package.json":
            try:
                data = json.loads(text)
            except ValueError:
                facts["scripts"][rel] = {"error": "invalid JSON"}
                continue
            scripts = data.get("scripts") or {}
            facts["scripts"][rel] = scripts
            if data.get("name") and rel == "package.json":
                node["name"] = data["name"]
            engines = data.get("engines") or {}
            if engines.get("node"):
                node["engines"] = engines["node"]
                node["min_declared"] = min_version(engines["node"])
            if data.get("license"):
                facts["license"][rel] = data["license"]
            bins = data.get("bin")
            if isinstance(bins, str):
                bins = {data.get("name", ""): bins}
            for name, target in (bins or {}).items():
                facts["entry_points"].append({"kind": "npm_bin", "name": name, "target": target})
            for section in ("dependencies", "devDependencies", "peerDependencies"):
                deps.update(k.lower() for k in (data.get(section) or {}))
        elif base == ".nvmrc":
            node.setdefault("pins", []).append({"file": rel, "version": text.strip()})
        elif base in (".python-version", "runtime.txt"):
            py.setdefault("pins", []).append({"file": rel, "version": text.strip().replace("python-", "")})
        elif base == ".tool-versions":
            for tool, ver in re.findall(r"^(python|nodejs|node)\s+(\S+)", text, re.M):
                target = py if tool == "python" else node
                target.setdefault("pins", []).append({"file": rel, "version": ver})
        elif base == "Dockerfile":
            images = re.findall(r"^\s*FROM\s+(\S+)", text, re.M | re.I)
            facts["docker"][rel] = {
                "from": images,
                "expose": re.findall(r"^\s*EXPOSE\s+(.+)$", text, re.M | re.I),
                "cmd": [c.strip() for c in re.findall(r"^\s*(?:CMD|ENTRYPOINT)\s+(.+)$", text, re.M | re.I)],
            }
            for image in images:
                m = re.match(r"(?:.*/)?python:(\d+\.\d+)", image)
                if m:
                    py.setdefault("pins", []).append({"file": rel, "version": m.group(1)})
                m = re.match(r"(?:.*/)?node:(\d+)", image)
                if m:
                    node.setdefault("pins", []).append({"file": rel, "version": m.group(1)})
        elif base == "Makefile":
            facts["make_targets"] = sorted(set(re.findall(r"^([A-Za-z0-9_.\-]+)\s*:(?!=)", text, re.M)) - {".PHONY"})
        elif base == "go.mod":
            m = re.search(r"^go\s+(\S+)", text, re.M)
            facts.setdefault("go", {})["version"] = m.group(1) if m else None
        elif base == "Cargo.toml":
            data = parse_toml(text)
            pkg = data.get("package", {}) if isinstance(data.get("package"), dict) else {}
            facts.setdefault("rust", {}).update({"name": pkg.get("name"), "rust_version": pkg.get("rust-version")})
    facts["dependencies"] = sorted(deps)

    # License file
    for rel in repo.files:
        if re.match(r"^(LICEN[CS]E|COPYING)(\.\w+)?$", rel, re.I):
            facts["license"]["file"] = rel
            facts["license"]["detected"] = detect_license(repo.text(rel))
            break

    # Code scan: entry points, CLIs, web apps, env vars, platform hints, stated versions
    env, dynamic = {}, set()
    stated = []
    for rel in repo.files:
        ext = os.path.splitext(rel)[1].lower()
        base = rel.rsplit("/", 1)[-1]
        if ext not in CODE_EXT and base != "Dockerfile":
            continue
        text = repo.text(rel)
        if text is None:
            continue
        test = is_test_path(rel)
        if ext == ".py":
            if re.search(r"if\s+__name__\s*==\s*['\"]__main__['\"]", text) or base == "__main__.py":
                if not test:
                    facts["entry_points"].append({"kind": "python_script", "path": rel})
            info = cli_info(text) if ("argparse" in text or "click" in text) else None
            if info and not test:
                facts["cli"][rel] = {"framework": info["framework"], "flags": sorted(info["flags"]),
                                     "subcommands": sorted(info["subcommands"])}
            for var, kind in re.findall(r"^(\w+)\s*=\s*(FastAPI|Flask|Starlette|Quart|Sanic)\(", text, re.M):
                module = rel[:-3].replace("/", ".")
                facts["web_apps"].append({"framework": kind, "target": "{}:{}".format(module, var), "path": rel})
            for m in re.finditer(r"(?i)python\s*(\d\.\d+)\s*\+", text):
                entry = {"file": rel, "version": m.group(1)}
                if not test and entry not in stated:
                    stated.append(entry)
            for m in re.finditer(r"sys\.version_info\s*(?:<|>=)\s*\((\d+),\s*(\d+)", text):
                entry = {"file": rel, "version": "{}.{}".format(m.group(1), m.group(2)), "enforced": True}
                if not test and entry not in stated:
                    stated.append(entry)
            if re.search(r"sys\.platform|os\.name\s*==|platform\.system\(", text):
                facts["platform_hints"].append(rel)
        elif ext in (".sh", ".bash", ".zsh", ".ps1") and not test:
            facts["entry_points"].append({"kind": "shell_script", "path": rel,
                                          "executable": os.access(os.path.join(repo.root, rel), os.X_OK)})
        for pattern, required in ENV_PATTERNS:
            for m in re.finditer(pattern, text):
                name = m.group(1)
                if len(name) < 2 or (pattern.startswith(r"\$") and name in SHELL_NOISE_VARS):
                    continue
                if in_comment(text, m.start(), ext):
                    continue
                line = text.count("\n", 0, m.start()) + 1
                entry = env.setdefault(name, {"required": False, "where": [], "tests_only": True})
                if len(entry["where"]) < 5:
                    entry["where"].append("{}:{}".format(rel, line))
                if not test:
                    entry["tests_only"] = False
                    if required:
                        entry["required"] = True
        if not test:
            for pattern in ENV_DEFAULTS:
                for m in re.finditer(pattern, text):
                    if m.group(1) in env and "default" not in env[m.group(1)]:
                        env[m.group(1)]["default"] = m.group(2).strip("'\"")
        for pattern in ENV_DYNAMIC:
            for m in re.finditer(pattern, text):
                if m.group(1):
                    dynamic.add(m.group(1))
        if base == "Dockerfile":
            for name in re.findall(r"^\s*(?:ENV|ARG)\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M):
                env.setdefault(name, {"required": False, "where": [rel], "tests_only": False})
    facts["env"] = dict(sorted(env.items()))
    facts["env_dynamic_prefixes"] = sorted(dynamic)
    if stated:
        py["stated_in_code"] = stated[:10]
    for rel in repo.files:
        if rel.rsplit("/", 1)[-1] in ENV_EXAMPLE_NAMES:
            names = re.findall(r"^\s*(?:export\s+)?#?\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", repo.text(rel) or "", re.M)
            facts["env_examples"][rel] = sorted(set(names))
    facts["uses_dotenv"] = any("load_dotenv" in (repo.text(r) or "") or "dotenv" in (repo.text(r) or "")[:4000]
                               for r in repo.files if r.endswith((".py", ".js", ".ts")) and not is_test_path(r))

    # CI
    for rel in repo.files:
        if rel.startswith(".github/workflows/") or rel in (".gitlab-ci.yml", ".circleci/config.yml",
                                                            "azure-pipelines.yml", ".travis.yml"):
            text = repo.text(rel) or ""
            entry = {}
            pyv = set()
            for raw in re.findall(r"python-version:\s*(.+)", text):
                pyv.update(re.findall(r"\b(\d\.\d+)\b", raw))
            nodev = set()
            for raw in re.findall(r"node-version:\s*(.+)", text):
                nodev.update(re.findall(r"\b(\d{2})\b", raw))
            oses = sorted(set(re.findall(r"\b(ubuntu|macos|windows)-(?:latest|\d)", text)))
            if pyv:
                entry["python"] = sorted(pyv)
            if nodev:
                entry["node"] = sorted(nodev)
            if oses:
                entry["os"] = oses
            entry["runs"] = [r.strip() for r in re.findall(r"^\s*(?:-\s*)?run:[ \t]*(?![|>])(\S.*)$", text, re.M)][:15]
            facts["ci"][rel] = entry

    # Tests
    tests = facts["tests"]
    test_files = [r for r in repo.files if is_test_path(r) and os.path.splitext(r)[1] in CODE_EXT]
    tests["files"] = len(test_files)
    for rel in ("pytest.ini", "tox.ini", "conftest.py", "tests/conftest.py"):
        if rel in repo.fileset and ("pytest" in (repo.text(rel) or "") or rel.endswith("conftest.py")
                                    or rel == "pytest.ini"):
            tests.setdefault("pytest_config", rel)
    commands = []
    py_tests = [r for r in test_files if r.endswith(".py")]
    if py_tests:
        uses_pytest = "pytest_config" in tests or "pytest" in deps or any(
            re.search(r"^\s*import pytest|^\s*from pytest", repo.text(r) or "", re.M) for r in py_tests)
        if uses_pytest:
            commands.append("python -m pytest")
        elif any("unittest" in (repo.text(r) or "") for r in py_tests):
            top = sorted({r.split("/")[0] for r in py_tests if "/" in r})
            start = top[0] if top else "."
            commands.append("python -m unittest discover -s {}".format(start))
    for rel, scripts in facts["scripts"].items():
        test = scripts.get("test") if isinstance(scripts, dict) else None
        if test and "no test specified" not in test:
            prefix = rel.rsplit("/", 1)[0] if "/" in rel else ""
            commands.append("npm --prefix {} test".format(prefix) if prefix else "npm test")
    if "test" in facts["make_targets"]:
        commands.append("make test")
    if "go.mod" in repo.fileset:
        commands.append("go test ./...")
    if "Cargo.toml" in repo.fileset:
        commands.append("cargo test")
    tests["commands"] = commands

    for rel in repo.files:
        if rel.endswith("SKILL.md"):
            m = re.search(r"^name:\s*(\S+)", (repo.text(rel) or "")[:2000], re.M)
            if m:
                facts["skills"].append({"name": m.group(1).strip("'\""), "path": rel})
        elif rel.startswith(".claude/commands/") and rel.endswith(".md"):
            facts["skills"].append({"name": rel.rsplit("/", 1)[-1][:-3], "path": rel})
    facts["remote"] = repo.remote()
    return facts


# ---------------------------------------------------------------- markdown parsing

def github_slug(text):
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def parse_markdown(text):
    lines = text.splitlines()
    doc = {"lines": lines, "blocks": [], "headings": [], "prose": []}
    fence = None
    for number, line in enumerate(lines, start=1):
        if fence:
            stripped = line.strip()
            if stripped.startswith(fence["marker"]) and set(stripped) <= {fence["marker"][0]}:
                doc["blocks"].append(fence)
                fence = None
            else:
                fence["lines"].append((number, line))
            continue
        m = re.match(r"^\s{0,3}(`{3,}|~{3,})\s*(.*)$", line)
        if m:
            info = m.group(2).strip()
            lang = re.sub(r"^\{?\.?", "", info.split()[0]).rstrip("}").lower() if info else ""
            fence = {"start": number, "lang": lang, "marker": m.group(1), "lines": []}
            continue
        h = re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if h:
            doc["headings"].append({"line": number, "level": len(h.group(1)), "text": h.group(2)})
        doc["prose"].append((number, line))
    if fence:
        doc["blocks"].append(fence)
    slugs, seen = set(), {}
    for h in doc["headings"]:
        slug = github_slug(h["text"])
        if slug in seen:
            seen[slug] += 1
            slug = "{}-{}".format(slug, seen[slug])
        else:
            seen[slug] = 0
        h["slug"] = slug
        slugs.add(slug)
    for m in re.finditer(r"<a\s+(?:name|id)=[\"']([^\"']+)[\"']", text):
        slugs.add(m.group(1))
    doc["slugs"] = slugs
    return doc


def split_operators(line):
    """Split a shell line on && || ; | outside quotes."""
    parts, buf, quote, i = [], "", None, 0
    while i < len(line):
        ch = line[i]
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            buf += ch
        elif line.startswith("&&", i) or line.startswith("||", i):
            parts.append(buf)
            buf = ""
            i += 1
        elif ch in ";|":
            parts.append(buf)
            buf = ""
        else:
            buf += ch
        i += 1
    parts.append(buf)
    return [p.strip() for p in parts if p.strip()]


def tokenize(segment, windows=False):
    tokens, buf, quote, has = [], "", None, False
    i = 0
    while i < len(segment):
        ch = segment[i]
        if quote:
            if ch == quote:
                quote = None
            else:
                buf += ch
        elif ch in "'\"":
            quote, has = ch, True
        elif ch == "\\" and not windows and i + 1 < len(segment):
            buf += segment[i + 1]
            has = True
            i += 1
        elif ch.isspace():
            if buf or has:
                tokens.append(buf)
            buf, has = "", False
        else:
            buf += ch
            has = True
        i += 1
    if buf or has:
        tokens.append(buf)
    out = []
    skip = False
    for tok in tokens:  # drop redirections
        if skip:
            skip = False
            continue
        if re.match(r"^\d?>{1,2}&?\d?$|^<$", tok):
            skip = not re.match(r"^\d?>&\d$", tok)
            continue
        if re.match(r"^\d?>{1,2}\S+", tok):
            continue
        out.append(tok)
    return out


def strip_comment(line):
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line


def command_lines(block):
    """Commands of a fenced block as (line, text, windows)."""
    lang = block["lang"]
    windows = lang in POWERSHELL_LANGS
    session = lang in ("console", "shell-session", "sh-session", "terminal", "bash session")
    out, pending, start = [], "", None
    for number, raw in block["lines"]:
        line = raw.strip()
        prompt = re.match(r"^(?:\$|%|>|❯|PS [^>]*>|PS>)\s+", line)
        if session and not pending and not prompt:
            continue
        if prompt:
            line = line[prompt.end():]
        if not pending and (not line or line.startswith("#") or re.match(r"^(?:REM|::)\b", line, re.I)):
            continue
        line = strip_comment(line)
        cont = line.endswith("\\") if not windows else line.endswith("`") or line.endswith("^")
        if cont:
            line = line[:-1]
        pending = (pending + " " + line).strip() if pending else line
        start = start or number
        if not cont:
            if pending:
                out.append((start, pending, windows))
            pending, start = "", None
    if pending:
        out.append((start, pending, windows))
    return out


def inline_code(line):
    return [m.group(2) for m in re.finditer(r"(`+)(.+?)\1", line)]


def strip_inline_code(line):
    return re.sub(r"(`+)(.+?)\1", " ", line)


# ---------------------------------------------------------------- audit

class Auditor:
    def __init__(self, repo, facts, readme_rel):
        self.repo = repo
        self.facts = facts
        self.readme = readme_rel
        self.readme_dir = readme_rel.rsplit("/", 1)[0] if "/" in readme_rel else ""
        self.items = []
        self.anchors = {repo.name.lower()}
        for s in facts["skills"]:
            self.anchors.add(s["name"].lower())
        for name in (facts["python"].get("name"), facts["node"].get("name")):
            if name:
                self.anchors.add(str(name).lower())
        self.clone_dirs = set()
        self.venvs = set()
        self.cli_calls = []  # (line, script rel, args) for --run-help
        self.mentioned_env = set()
        self.all_flags = set()
        for info in facts["cli"].values():
            self.all_flags.update(info["flags"])

    def add(self, status, kind, line, text, detail=""):
        key = (status, kind, line, text, detail)
        if any((i["status"], i["kind"], i["line"], i["text"], i["detail"]) == key for i in self.items):
            return
        self.items.append({"status": status, "kind": kind, "line": line, "text": text, "detail": detail})

    # -- path helpers
    def resolve(self, token, cwd=""):
        """Map a README path to a repository-relative path, or None when it is outside the repo."""
        tok = token.strip().strip("'\"")
        tok = tok.replace("\\", "/")
        home = re.match(r"^(?:~|\$HOME|\$\{HOME\}|\$env:USERPROFILE|%USERPROFILE%|\$env:HOME)(/|$)", tok, re.I)
        if home or os.path.isabs(tok) or re.match(r"^[A-Za-z]:/", tok):
            parts = [p for p in tok.split("/") if p]
            for i in range(len(parts) - 1, -1, -1):
                if parts[i].lower() in self.anchors:
                    return "/".join(parts[i + 1:])
            return None
        joined = os.path.normpath(os.path.join(cwd or ".", tok)).replace("\\", "/")
        if joined == ".":
            return ""
        if joined.startswith("../") or joined == "..":
            return None
        return joined

    def check_path(self, kind, line, token, cwd="", text=None, must=True):
        rel = self.resolve(token, cwd)
        shown = text or token
        if rel is None:
            self.add(UNVERIFIED, kind, line, shown, "path is outside the repository")
            return None
        if self.repo.exists(rel):
            self.add(OK, kind, line, shown, rel or ".")
            return rel
        if self.repo.on_disk_only(rel):
            self.add(WRONG if must else UNVERIFIED, kind, line, shown,
                     "{} exists locally but is not published (git-ignored or untracked-ignored)".format(rel))
            return None
        self.add(WRONG if must else UNVERIFIED, kind, line, shown, "{} does not exist".format(rel))
        return None

    # -- commands
    def check_command(self, line, text, windows=False, state=None):
        state = state if state is not None else {"cwd": ""}
        if re.match(r"^/[a-z][\w\-]*(\s|$)", text):
            self.check_slash(line, text)
            return
        for segment in split_operators(text):
            tokens = tokenize(segment, windows)
            self.check_segment(line, segment, tokens, state)

    def check_slash(self, line, text):
        name = text.split()[0][1:]
        names = {s["name"] for s in self.facts["skills"]}
        if not names:
            return
        if name in names:
            self.add(OK, "slash-command", line, text, "skill or command '{}' exists".format(name))
        else:
            self.add(WRONG, "slash-command", line, text,
                     "no skill or command named '{}' (found: {})".format(name, ", ".join(sorted(names))))

    def check_segment(self, line, segment, tokens, state):
        while tokens:
            tok = tokens[0]
            m = re.match(r"^(?:\$env:)?([A-Za-z_][A-Za-z0-9_]*)=", tok)
            if m:
                self.env_claim(line, m.group(1), "set in a command")
                tokens = tokens[1:]
            elif tok.lower().startswith("$env:") and len(tokens) > 1 and tokens[1] == "=":
                self.env_claim(line, tok[5:], "set in a command")
                tokens = tokens[3:]
            elif tok in ("env",):
                tokens = tokens[1:]
                while tokens and tokens[0].startswith("-"):
                    if tokens[0] in ("-u", "--unset") and len(tokens) > 1:
                        tokens = tokens[2:]
                    else:
                        tokens = tokens[1:]
            elif tok in ("sudo", "time", "nohup", "exec", "command", "&", "call"):
                tokens = tokens[1:]
            elif tok in ("export", "set", "setx") and len(tokens) > 1:
                name = re.split(r"[= ]", tokens[1])[0]
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
                    self.env_claim(line, name, "set in a command")
                return
            else:
                break
        if not tokens:
            return
        cmd, args = tokens[0], tokens[1:]
        low = cmd.lower().replace("\\", "/")
        base = low.rsplit("/", 1)[-1]
        if PLACEHOLDER.search(cmd):
            return
        if VENV_PYTHON.search(low):
            venv = VENV_PYTHON.search(low).group(1)
            if venv not in self.venvs:
                self.add(UNVERIFIED, "command", line, segment,
                         "uses {} but the README never creates that virtual environment".format(cmd))
            self.check_python(line, segment, args, state)
        elif PYTHON_BIN.match(base):
            self.check_python(line, segment, args, state)
        elif base in ("pip", "pip3"):
            self.check_pip(line, segment, args, state)
        elif base in ("npm", "pnpm", "yarn", "bun", "npx"):
            self.check_node(line, segment, base, args, state)
        elif base in ("uvicorn", "gunicorn", "hypercorn"):
            self.check_asgi(line, segment, args, base)
        elif base == "pytest":
            self.check_pytest(line, segment)
        elif base == "make":
            self.check_make(line, segment, args)
        elif base in ("docker", "docker-compose", "podman"):
            self.check_docker(line, segment, base, args, state)
        elif base in ("cp", "copy", "copy-item", "mv", "move"):
            srcs = [a for a in args if not a.startswith("-")]
            if srcs and not PLACEHOLDER.search(srcs[0]):
                self.check_path("command", line, srcs[0], state["cwd"], text=segment)
        elif base in ("cd", "set-location", "pushd"):
            self.check_cd(line, segment, args, state)
        elif base in ("source", "."):
            if args:
                target = args[0].replace("\\", "/")
                venv = target.split("/")[0]
                if "activate" in target and (venv in self.venvs or venv.lstrip(".") in
                                             {v.lstrip(".") for v in self.venvs}):
                    self.add(OK, "command", line, segment, "activates the virtual environment created above")
                else:
                    self.check_path("command", line, args[0], state["cwd"], text=segment)
        elif base == "git":
            self.check_git(line, segment, args)
        elif base in ("node", "deno", "bash", "sh", "zsh", "pwsh", "powershell", "ts-node", "tsx"):
            files = [a for a in args if not a.startswith("-")]
            if files and re.search(r"\.\w+$|/", files[0]):
                self.check_path("command", line, files[0], state["cwd"], text=segment)
            else:
                self.add(INFO, "command", line, segment, "interpreter call, nothing to resolve")
        elif base in ("go", "cargo", "mvn", "gradle", "./gradlew", "dotnet", "bundle", "rake", "tox", "nox"):
            manifest = {"go": "go.mod", "cargo": "Cargo.toml", "mvn": "pom.xml", "gradle": "build.gradle",
                        "bundle": "Gemfile", "tox": "tox.ini", "nox": "noxfile.py"}.get(base)
            if manifest and manifest not in self.repo.fileset:
                self.add(WRONG, "command", line, segment, "{} needs {}, which does not exist".format(base, manifest))
            else:
                self.add(OK if manifest else UNVERIFIED, "command", line, segment,
                         "{} found".format(manifest) if manifest else "toolchain command not checked")
        elif "/" in low or re.search(r"\.(sh|py|ps1|bat|cmd|js)$", low):
            rel = self.check_path("command", line, cmd, state["cwd"], text=segment)
            if rel and rel.endswith(".py"):
                self.check_script_args(line, segment, rel, args)
            elif rel and rel.endswith(".sh") and not os.access(os.path.join(self.repo.root, rel), os.X_OK):
                self.add(WRONG, "command", line, segment, "{} is not executable (chmod +x or call it with bash)".format(rel))
        elif cmd.lower() in SHELL_KEYWORDS:
            self.add(INFO, "command", line, segment, "shell syntax, not a command")
        elif cmd in COMMON_TOOLS or base in COMMON_TOOLS:
            self.add(INFO, "command", line, segment, "external tool, not checked")
        else:
            names = {e.get("name") for e in self.facts["entry_points"] if e.get("name")}
            if cmd in names:
                self.add(OK, "command", line, segment, "console script '{}' is declared".format(cmd))
            else:
                self.add(UNVERIFIED, "command", line, segment,
                         "'{}' is not defined in this repository; check it is a documented dependency".format(cmd))

    def check_python(self, line, segment, args, state):
        i = 0
        while i < len(args) and args[i].startswith("-") and args[i] not in ("-m", "-c"):
            i += 2 if args[i] in ("-X", "-W") else 1
        rest = args[i:]
        if not rest:
            self.add(INFO, "command", line, segment, "interactive interpreter")
            return
        if rest[0] == "-c":
            self.add(INFO, "command", line, segment, "inline code, not checked")
            return
        if rest[0] == "-m" and len(rest) > 1:
            module, margs = rest[1], rest[2:]
            if module == "venv":
                target = next((a for a in margs if not a.startswith("-")), None)
                if target:
                    self.venvs.add(target.replace("\\", "/").strip("/"))
                self.add(OK, "command", line, segment, "standard library module")
            elif module == "pip":
                self.check_pip(line, segment, margs, state)
            elif module == "pytest":
                self.check_pytest(line, segment)
            elif module == "unittest":
                start = margs[margs.index("-s") + 1] if "-s" in margs and margs.index("-s") + 1 < len(margs) else None
                if start:
                    self.check_path("command", line, start, state["cwd"], text=segment)
                elif self.facts["tests"].get("files"):
                    self.add(OK, "command", line, segment, "test files exist")
                else:
                    self.add(WRONG, "command", line, segment, "no test files found")
            elif module in ("uvicorn", "gunicorn", "hypercorn"):
                self.check_asgi(line, segment, margs, module)
            elif module in STDLIB_MODULES:
                self.add(OK, "command", line, segment, "standard library module")
            else:
                self.check_module(line, segment, module, margs, state)
            return
        script = rest[0]
        if PLACEHOLDER.search(script):
            return
        rel = self.check_path("command", line, script, state["cwd"], text=segment)
        if rel:
            self.check_script_args(line, segment, rel, rest[1:])

    def check_module(self, line, segment, module, margs, state):
        path = module.replace(".", "/")
        base = state["cwd"] + "/" if state["cwd"] else ""
        for candidate in (path + ".py", path + "/__main__.py"):
            if self.repo.exists(base + candidate):
                self.add(OK, "command", line, segment, "module {} exists".format(base + candidate))
                self.check_script_args(line, segment, base + candidate, margs)
                return
        top = module.split(".")[0]
        if self.repo.exists(base + top) or self.repo.exists(base + top + ".py"):
            self.add(WRONG, "command", line, segment, "module {} not found in the repository".format(module))
        elif top.lower().replace("_", "-") in self.facts["dependencies"]:
            self.add(OK, "command", line, segment, "module of declared dependency {}".format(top))
        else:
            self.add(UNVERIFIED, "command", line, segment, "module {} is neither in the repo nor a declared dependency".format(module))

    def check_script_args(self, line, segment, rel, args):
        # Drop <placeholder text> spans, which may contain words such as "--apply"
        kept, depth = [], 0
        for a in args:
            if depth or a.startswith("<"):
                depth = 0 if a.endswith(">") else 1
                continue
            kept.append(a)
        args = kept
        info = self.facts["cli"].get(rel)
        flags = [a.split("=", 1)[0] for a in args if a.startswith("-") and a != "-" and not re.match(r"^-\d", a)]
        positionals = [a for a in args if not a.startswith("-")]
        if info is None:
            if flags:
                self.add(UNVERIFIED, "flag", line, segment, "{} has no argparse/click parser to check {}".format(rel, " ".join(flags)))
            return
        self.cli_calls.append((line, rel, args))
        for flag in flags:
            if flag in info["flags"]:
                self.add(OK, "flag", line, flag, "defined in {}".format(rel))
            else:
                self.add(WRONG, "flag", line, flag, "{} defines no {} (has: {})".format(
                    rel, flag, ", ".join(f for f in info["flags"] if f.startswith("--"))))
        if info["subcommands"]:
            subs = [p for p in positionals if p in info["subcommands"]]
            if positionals and not subs and not PLACEHOLDER.search(positionals[0]):
                self.add(WRONG, "command", line, segment, "{} has subcommands {}; '{}' is not one".format(
                    rel, ", ".join(sorted(info["subcommands"])), positionals[0]))
            elif not positionals and "--help" not in flags and "-h" not in flags:
                self.add(WRONG, "command", line, segment, "{} needs a subcommand ({})".format(
                    rel, ", ".join(sorted(info["subcommands"]))))

    def check_pip(self, line, segment, args, state):
        if not args or args[0] not in ("install", "i"):
            self.add(INFO, "command", line, segment, "pip command")
            return
        i = 1
        targets = []
        while i < len(args):
            a = args[i]
            if a in ("-r", "--requirement", "-c", "--constraint") and i + 1 < len(args):
                self.check_path("command", line, args[i + 1], state["cwd"], text=segment)
                i += 2
                continue
            if a in ("-e", "--editable") and i + 1 < len(args):
                targets.append(args[i + 1])
                i += 2
                continue
            if not a.startswith("-"):
                targets.append(a)
            i += 1
        for t in targets:
            if t.startswith((".", "/")) or t.startswith("~"):
                rel = self.resolve(t.split("[")[0], state["cwd"])
                if rel is None:
                    self.add(UNVERIFIED, "command", line, segment, "install path outside the repo")
                    continue
                prefix = rel + "/" if rel else ""
                if any(prefix + m in self.repo.fileset for m in ("pyproject.toml", "setup.py")):
                    self.add(OK, "command", line, segment, "installable project at {}".format(rel or "."))
                else:
                    self.add(WRONG, "command", line, segment, "no pyproject.toml or setup.py at {}".format(rel or "."))
            elif t.lower() in ("pip", "setuptools", "wheel", "--upgrade"):
                self.add(INFO, "command", line, segment, "tooling")
            else:
                name = re.split(r"[\[=<>~!]", t)[0].lower()
                own = (self.facts["python"].get("name") or "").lower()
                if own and name == own:
                    self.add(UNVERIFIED, "command", line, segment, "installs '{}' from an index; check it is published".format(t))
                else:
                    self.add(INFO, "command", line, segment, "installs third-party package {}".format(t))

    def package_json(self, state, args):
        prefix = None
        rest = []
        i = 0
        while i < len(args):
            if args[i] in ("--prefix", "-C", "--cwd", "--dir") and i + 1 < len(args):
                prefix = args[i + 1]
                i += 2
                continue
            if args[i].startswith("--prefix="):
                prefix = args[i].split("=", 1)[1]
            else:
                rest.append(args[i])
            i += 1
        folder = self.resolve(prefix, state["cwd"]) if prefix else state["cwd"]
        return folder, rest

    def check_node(self, line, segment, tool, args, state):
        folder, rest = self.package_json(state, args)
        if folder is None:
            self.add(UNVERIFIED, "command", line, segment, "package folder outside the repository")
            return
        pj = (folder + "/package.json") if folder else "package.json"
        if tool == "npx":
            name = next((a for a in rest if not a.startswith("-")), "")
            if name.lower() in self.facts["dependencies"]:
                self.add(OK, "command", line, segment, "{} is a declared dependency".format(name))
            else:
                self.add(UNVERIFIED, "command", line, segment, "npx {} is not a declared dependency".format(name))
            return
        if pj not in self.repo.fileset:
            self.add(WRONG, "command", line, segment, "{} does not exist".format(pj))
            return
        scripts = self.facts["scripts"].get(pj) or {}
        sub = rest[0] if rest else "install"
        if sub in ("run", "run-script") and len(rest) > 1:
            script = rest[1]
        elif sub in ("test", "t", "tst", "start", "stop", "restart"):
            script = {"t": "test", "tst": "test"}.get(sub, sub)
            if script == "start" and "start" not in scripts and (folder + "/server.js").lstrip("/") in self.repo.fileset:
                self.add(OK, "command", line, segment, "npm start runs server.js")
                return
        elif sub == "ci":
            lock = [(folder + "/" + n).lstrip("/") for n in ("package-lock.json", "npm-shrinkwrap.json")]
            if tool == "npm" and not any(l in self.repo.fileset for l in lock):
                self.add(WRONG, "command", line, segment, "npm ci needs package-lock.json in {}".format(folder or "."))
            else:
                self.add(OK, "command", line, segment, "lock file present")
            return
        elif sub in ("install", "i", "add", "--frozen-lockfile"):
            self.add(OK, "command", line, segment, "{} exists".format(pj))
            return
        elif tool in ("yarn", "pnpm", "bun") and not sub.startswith("-"):
            script = sub
        else:
            self.add(INFO, "command", line, segment, "{} {} not checked".format(tool, sub))
            return
        if script in scripts:
            self.add(OK, "command", line, segment, "script '{}' in {}".format(script, pj))
        else:
            self.add(WRONG, "command", line, segment, "{} has no script '{}' (has: {})".format(
                pj, script, ", ".join(sorted(scripts)) or "none"))

    def check_asgi(self, line, segment, args, server):
        spec = next((a for a in args if ":" in a and not a.startswith("-") and not a.startswith("http")), None)
        if server not in self.facts["dependencies"] and not any(server in d for d in self.facts["dependencies"]):
            self.add(UNVERIFIED, "command", line, segment, "{} is not a declared dependency".format(server))
        if not spec:
            return
        module, _, var = spec.partition(":")
        rel = module.replace(".", "/") + ".py"
        if rel not in self.repo.fileset:
            self.add(WRONG, "command", line, segment, "{} does not exist".format(rel))
            return
        text = self.repo.text(rel) or ""
        if re.search(r"^{}\s*[:=]".format(re.escape(var.split("(")[0])), text, re.M) or "def {}(".format(var.split("(")[0]) in text:
            self.add(OK, "command", line, segment, "{} defines {}".format(rel, var))
        else:
            self.add(WRONG, "command", line, segment, "{} defines no '{}'".format(rel, var))

    def check_pytest(self, line, segment):
        deps = self.facts["dependencies"]
        if "pytest" in deps or self.facts["tests"].get("pytest_config"):
            self.add(OK, "command", line, segment, "pytest is configured or declared")
        else:
            self.add(UNVERIFIED, "command", line, segment, "pytest is not declared as a dependency")

    def check_make(self, line, segment, args):
        if "Makefile" not in self.repo.fileset:
            self.add(WRONG, "command", line, segment, "no Makefile")
            return
        targets = [a for a in args if not a.startswith("-") and "=" not in a] or ["(default)"]
        for t in targets:
            if t == "(default)" or t in self.facts["make_targets"]:
                self.add(OK, "command", line, segment, "make target {}".format(t))
            else:
                self.add(WRONG, "command", line, segment, "Makefile has no target '{}'".format(t))

    def check_docker(self, line, segment, base, args, state):
        sub = args[0] if args else ""
        if base == "docker-compose" or sub == "compose":
            names = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
            if any(n in self.repo.fileset for n in names):
                self.add(OK, "command", line, segment, "compose file present")
            else:
                self.add(WRONG, "command", line, segment, "no compose file")
        elif sub in ("build", "buildx"):
            dockerfile = None
            if "-f" in args and args.index("-f") + 1 < len(args):
                dockerfile = args[args.index("-f") + 1]
            ctx = [a for a in args[1:] if not a.startswith("-")]
            ctx_dir = ctx[-1] if ctx else "."
            path = dockerfile or (ctx_dir.rstrip("/") + "/Dockerfile")
            self.check_path("command", line, path, state["cwd"], text=segment)
        elif sub == "run":
            if "--env-file" in args and args.index("--env-file") + 1 < len(args):
                f = args[args.index("--env-file") + 1]
                rel = self.resolve(f, state["cwd"])
                if rel and (self.repo.exists(rel) or self.repo.check_ignored(rel)):
                    self.add(OK, "command", line, segment, "{} is a user-created, git-ignored file".format(rel))
            self.add(INFO, "command", line, segment, "docker run, image built above")
        else:
            self.add(INFO, "command", line, segment, "docker command")

    def check_cd(self, line, segment, args, state):
        if not args:
            return
        target = args[-1].strip("'\"").replace("\\", "/").rstrip("/")
        last = target.rsplit("/", 1)[-1]
        if last in self.clone_dirs or last.lower() in self.anchors:
            state["cwd"] = ""
            self.add(OK, "command", line, segment, "enters the cloned repository")
            return
        if PLACEHOLDER.search(target):
            return
        rel = self.resolve(target, state["cwd"])
        if rel is not None and self.repo.is_dir(rel):
            state["cwd"] = rel
            self.add(OK, "command", line, segment, "directory {} exists".format(rel))
        elif rel is None:
            self.add(INFO, "command", line, segment, "changes to a directory outside the repository")
        else:
            self.add(WRONG, "command", line, segment, "directory {} does not exist".format(rel))

    def check_git(self, line, segment, args):
        if args and args[0] == "clone":
            rest = [a for a in args[1:] if not a.startswith("-")]
            if not rest:
                return
            url = rest[0]
            name = re.sub(r"\.git$", "", url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1])
            target = rest[1].strip("'\"").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] if len(rest) > 1 else name
            self.clone_dirs.add(target)
            remote = self.facts.get("remote")
            if re.search(r"\$(?:\{?[A-Za-z_]|env:)|%[A-Za-z_]+%", url):
                self.add(NOTE, "clone-url", line, url, "templated URL (shell variable), not checked")
            elif remote:
                if norm_url(remote) == norm_url(url):
                    self.add(OK, "clone-url", line, url, "matches the origin remote")
                else:
                    self.add(WRONG, "clone-url", line, url, "origin remote is {}".format(remote))
            elif name.lower() in self.anchors:
                self.add(UNVERIFIED, "clone-url", line, url, "no origin remote; only the repository name could be checked")
            else:
                self.add(UNVERIFIED, "clone-url", line, url, "no origin remote and the name differs from the folder")
        else:
            self.add(INFO, "command", line, segment, "git command")

    # -- other claims
    def env_claim(self, line, name, how):
        if how == "set in a command" and RUNTIME_ENV.match(name):
            self.add(NOTE, "env", line, name, "runtime variable for the interpreter or toolchain, not read by the project")
            return
        self.mentioned_env.add(name)
        env = self.facts["env"]
        examples = set()
        for names in self.facts["env_examples"].values():
            examples.update(names)
        if name in env:
            self.add(OK, "env", line, name, "read in {}".format(env[name]["where"][0]))
        elif name in examples:
            self.add(OK, "env", line, name, "listed in an env example file")
        elif any(name.startswith(p) for p in self.facts["env_dynamic_prefixes"]):
            self.add(OK, "env", line, name, "matches a dynamic name in the code")
        else:
            hit = self.grep_word(name)
            if hit:
                self.add(OK, "env", line, name, "referenced in {}".format(hit))
            else:
                self.add(WRONG, "env", line, name, "not referenced anywhere in the code ({})".format(how))

    def grep_word(self, word):
        pattern = re.compile(r"\b{}\b".format(re.escape(word)))
        for rel in self.repo.files:
            if rel.lower().endswith((".md", ".rst", ".txt")) or rel == self.readme:
                continue
            text = self.repo.text(rel)
            if text and pattern.search(text):
                return rel
        return None

    def check_tables(self, doc):
        """Compare a 'Default' column of env var tables with the defaults in the code."""
        env = self.facts["env"]
        lines = doc["lines"]
        prose_numbers = {n for n, _ in doc["prose"]}
        i = 0
        while i + 1 < len(lines):
            head, sep = lines[i], lines[i + 1]
            if (i + 1) not in prose_numbers or not head.strip().startswith("|") or not re.match(r"^\s*\|?\s*:?-{3,}", sep):
                i += 1
                continue
            cells = [c.strip().lower() for c in head.strip().strip("|").split("|")]
            col = next((k for k, c in enumerate(cells) if re.search(r"default|varsayılan|standard|standart", c)), None)
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if col is not None and col < len(row):
                    names = re.findall(r"`([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)`", row[0])
                    value = row[col]
                    literal = re.fullmatch(r"`([^`]*)`|(-?\d+(?:[.,]\d+)?)", value)
                    for name in names:
                        code = env.get(name, {}).get("default")
                        if code is None or not literal or len(names) > 1 and code != env.get(names[0], {}).get("default"):
                            continue
                        claimed = (literal.group(1) if literal.group(1) is not None else literal.group(2)).replace(",", ".")
                        if claimed.strip().lower() == code.strip().lower():
                            self.add(OK, "default", i + 1, "{} = {}".format(name, claimed), "matches the code default")
                        else:
                            self.add(WRONG, "default", i + 1, "{} = {}".format(name, claimed),
                                     "code default is {} ({})".format(code, env[name]["where"][0]))
                i += 1

    def check_required(self, doc):
        env = self.facts["env"]
        heads = doc["headings"]
        for idx, h in enumerate(heads):
            if not re.search(r"(?i)required|mandatory|zorunlu|gerekli", h["text"]):
                continue
            end = heads[idx + 1]["line"] if idx + 1 < len(heads) else len(doc["lines"]) + 1
            for number in range(h["line"] + 1, end):
                for name in re.findall(r"`([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)`", doc["lines"][number - 1]):
                    entry = env.get(name)
                    if entry and entry.get("default") not in (None, "", "None") and not entry["required"]:
                        self.add(NOTE, "env", number, name, "listed as required, but the code falls back to {!r} ({})".format(
                            entry["default"], entry["where"][0]))
                        break

    def check_links(self, doc):
        for number, line in doc["prose"]:
            clean = strip_inline_code(line)
            targets = re.findall(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'(][^)]*)?\)", clean)
            targets += re.findall(r"(?:src|href)\s*=\s*[\"']([^\"']+)[\"']", clean)
            m = re.match(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)", clean)
            if m:
                targets.append(m.group(1))
            for target in targets:
                self.check_link(number, target, doc)

    def check_link(self, number, target, doc):
        low = target.lower()
        if re.match(r"^[a-z][a-z0-9+.\-]*:", low):
            if re.search(r"shields\.io|badge\.svg|badge\.fury|codecov\.io|travis-ci|circleci\.com|readthedocs", low):
                self.check_badge(number, target)
            return
        if target.startswith("//"):
            return
        path, _, frag = target.partition("#")
        path = unquote(path.split("?", 1)[0])
        if not path:
            if frag and unquote(frag).lower() not in doc["slugs"] and frag not in doc["slugs"]:
                self.add(WRONG, "anchor", number, target, "no heading produces #{}".format(frag))
            elif frag:
                self.add(OK, "anchor", number, target, "heading exists")
            return
        base = path if path.startswith("/") else os.path.join(self.readme_dir, path)
        rel = self.resolve(base.lstrip("/") if path.startswith("/") else base)
        if rel is None:
            self.add(WRONG, "link", number, target, "points outside the repository")
            return
        if not self.check_path("link", number, rel, "", text=target):
            return
        if frag and rel.lower().endswith((".md", ".markdown")):
            other = parse_markdown(self.repo.text(rel) or "")
            if unquote(frag).lower() not in other["slugs"]:
                self.add(WRONG, "anchor", number, target, "{} has no heading #{}".format(rel, frag))

    def check_badge(self, number, url):
        m = re.search(r"/actions/workflows/([^/]+)/badge\.svg", url)
        if m:
            rel = ".github/workflows/" + m.group(1)
            if rel in self.repo.fileset:
                self.add(OK, "badge", number, url, "workflow {} exists".format(rel))
            else:
                self.add(WRONG, "badge", number, url, "workflow {} does not exist".format(rel))
        elif "codecov" in url.lower():
            ci = " ".join(self.repo.text(r) or "" for r in self.facts["ci"])
            status = OK if "codecov" in ci.lower() else WRONG
            self.add(status, "badge", number, url, "coverage upload {} in CI".format("found" if status == OK else "not found"))
        elif "img.shields.io/badge/" in url.lower():
            self.add(UNVERIFIED, "badge", number, url, "static badge; check its text is true")
        else:
            self.add(UNVERIFIED, "badge", number, url, "badge depends on an external service being set up")

    def check_inline(self, doc):
        for number, line in doc["prose"]:
            for code in inline_code(line):
                code = code.strip()
                if not code:
                    continue
                first = code.split()[0]
                runnable = (PYTHON_BIN.match(first) or first in ("pip", "pip3", "npm", "yarn", "pnpm", "npx", "make",
                                                                  "docker", "uvicorn", "pytest")
                            or VENV_PYTHON.search(first) or re.match(r"^(?:\./|scripts/)", first)
                            or re.match(r"^[A-Z][A-Z0-9_]*=\S+\s+\S", code))
                if " " in code and runnable:
                    self.check_command(number, code)
                    continue
                if re.match(r"^/[a-z][\w\-]*$", code):
                    self.check_slash(number, code)
                    continue
                m = re.match(r"^([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?:=\S*)?$", code)
                if m:
                    self.env_claim(number, m.group(1), "named in the README")
                    continue
                if re.match(r"^--[a-z][\w\-]*$", code):
                    if code in self.all_flags:
                        self.add(OK, "flag", number, code, "defined by a repository CLI")
                    elif self.grep_word(code.lstrip("-")) is None:
                        self.add(UNVERIFIED, "flag", number, code, "no repository CLI defines it")
                    continue
                if self.looks_like_path(code):
                    self.check_inline_path(number, code)

    def looks_like_path(self, code):
        if " " in code or code.startswith(("-", "$", "@", "#", "http", "<", "*")) or ":" in code or "*" in code:
            return False
        if PLACEHOLDER.search(code) or "=" in code or "(" in code:
            return False
        if "/" in code:
            return bool(re.match(r"^[\w.~\-]+(/[\w.\-]+)*/?$", code)) and not re.match(r"^\d", code)
        return bool(re.match(r"^\.?[\w\-]+(\.[\w\-]+)*\.(py|js|ts|tsx|json|toml|yml|yaml|md|txt|cfg|ini|sh|ps1|lock|example|sample|env|html|css|sql|csv)$", code)) \
            or code in ("Dockerfile", "Makefile", "LICENSE", ".gitignore", ".env")

    def check_inline_path(self, number, code):
        rel = self.resolve(code)
        if rel is None:
            if code.startswith("~") or os.path.isabs(code):
                return  # a user path such as an install location
            self.add(UNVERIFIED, "path", number, code, "outside the repository")
            return
        if self.repo.exists(rel) or self.repo.exists(os.path.join(self.readme_dir, rel).replace("\\", "/")):
            self.add(OK, "path", number, code, "exists")
            return
        if "/" not in rel.rstrip("/"):
            if rel in self.repo.by_base:
                self.add(OK, "path", number, code, "found at {}".format(self.repo.by_base[rel][0]))
            elif self.repo.check_ignored(rel):
                self.add(OK, "path", number, code, "user-created file, git-ignored")
            else:
                self.add(NOTE, "path", number, code, "no such file in the repository; check whether the README means a repo file")
            return
        if self.repo.on_disk_only(rel):
            self.add(NOTE, "path", number, code, "git-ignored: fine if it is created at runtime or by the user, wrong if the README expects it in a fresh clone")
        elif self.repo.exists(rel.split("/")[0]):
            self.add(WRONG, "path", number, code, "{} does not exist".format(rel))
        else:
            self.add(UNVERIFIED, "path", number, code, "does not exist in the repository")

    def check_tree(self, block):
        entries = []
        for number, raw in block["lines"]:
            if not raw.strip():
                continue
            cleaned = re.sub(r"[│├└─┬┼|`]", " ", raw.replace("\t", "    "))
            m = re.match(r"^(\s*)([\w.\-][\w.\-/]*)(\s{2,}.*|\s+#.*)?$", cleaned)
            if not m:
                return
            entries.append((number, len(m.group(1)), m.group(2)))
        if len(entries) < 3 or not any(e[2].endswith("/") for e in entries):
            return
        stack = []
        first = entries[0]
        if first[2].endswith("/") and first[2].rstrip("/").lower() in self.anchors and not self.repo.exists(first[2]):
            entries = entries[1:]  # the tree starts with the repository folder itself
        for number, indent, name in entries:
            if name in ("...", "..") or PLACEHOLDER.search(name):
                continue
            while stack and stack[-1][0] >= indent:
                stack.pop()
            parent = stack[-1][1] if stack else ""
            full = (parent + "/" + name.rstrip("/")) if parent else name.rstrip("/")
            if self.repo.exists(full):
                self.add(OK, "tree", number, name, full)
            elif self.repo.on_disk_only(full):
                self.add(NOTE, "tree", number, name, "{} is git-ignored; mark it as created at runtime".format(full))
            else:
                self.add(WRONG, "tree", number, name, "{} does not exist".format(full))
            if name.endswith("/"):
                stack.append((indent, full))

    def check_versions(self, doc):
        py = self.facts["python"]
        evidence = []
        if py.get("min_declared"):
            evidence.append(("declared", py["min_declared"], py.get("requires_python")))
        for p in py.get("pins", []):
            evidence.append(("pin", p["version"], p["file"]))
        for rel, entry in self.facts["ci"].items():
            for v in entry.get("python", []):
                evidence.append(("ci", v, rel))
        for s in py.get("stated_in_code", []):
            evidence.append(("stated", s["version"], s["file"]))
        seen = set()
        for number, line in doc["prose"]:
            for m in re.finditer(r"(?i)\bpython\s*(?:version\s*)?(\d)\.(\d{1,2})\b", line):
                version = "{}.{}".format(m.group(1), m.group(2))
                if (number, version) in seen:
                    continue
                seen.add((number, version))
                self.version_claim(number, "Python " + version, version, evidence)
                self.syntax_check(number, version)
        node = self.facts["node"]
        nevidence = []
        if node.get("min_declared"):
            nevidence.append(("declared", node["min_declared"], node.get("engines")))
        for p in node.get("pins", []):
            nevidence.append(("pin", re.sub(r"^v", "", p["version"]).split(".")[0], p["file"]))
        for rel, entry in self.facts["ci"].items():
            for v in entry.get("node", []):
                nevidence.append(("ci", v, rel))
        for number, line in doc["prose"]:
            for m in re.finditer(r"(?i)\bnode(?:\.js)?\s*(?:version\s*)?v?(\d{2})\b", line):
                self.version_claim(number, "Node " + m.group(1), m.group(1), nevidence, major=True)

    def version_claim(self, number, text, version, evidence, major=False):
        def same(a, b):
            a, b = str(a), str(b)
            return a.split(".")[0] == b.split(".")[0] if major else a == b or a.startswith(b + ".") or b.startswith(a + ".")
        declared = [e for e in evidence if e[0] == "declared"]
        if declared:
            if same(declared[0][1], version):
                self.add(OK, "version", number, text, "matches declared {}".format(declared[0][2]))
            else:
                self.add(WRONG, "version", number, text, "declared minimum is {} ({})".format(declared[0][1], declared[0][2]))
            return
        matches = [e for e in evidence if same(e[1], version)]
        if matches:
            self.add(OK, "version", number, text, "{} in {}".format(matches[0][0], matches[0][2]))
        elif evidence:
            self.add(UNVERIFIED, "version", number, text, "repo shows {}".format(
                ", ".join("{} {} ({})".format(e[0], e[1], e[2]) for e in evidence[:4])))
        else:
            self.add(UNVERIFIED, "version", number, text, "nothing in the repo states or enforces a version")

    def syntax_check(self, number, version):
        try:
            target = tuple(int(x) for x in version.split("."))
        except ValueError:
            return
        problems = []
        for rel in self.repo.files:
            if not rel.endswith(".py") or is_test_path(rel):
                continue
            text = self.repo.text(rel)
            if text is None:
                continue
            try:
                tree = ast.parse(text, feature_version=target)
            except ValueError:
                return  # this interpreter cannot check that old a grammar
            except SyntaxError as exc:
                problems.append("{}:{} {}".format(rel, exc.lineno, exc.msg))
                continue
            for node, guarded in walk_imports(tree):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for name in names:
                    need = NEWER_STDLIB.get(name.split(".")[0])
                    if need and need > target and not guarded:
                        problems.append("{}:{} imports {} (Python {}.{}+)".format(rel, node.lineno, name, *need))
        if problems:
            self.add(WRONG, "version", number, "Python " + version,
                     "code needs a newer Python: " + "; ".join(problems[:3]))

    def check_license(self, doc):
        lic = self.facts["license"]
        detected = lic.get("detected")
        section = None
        for h in doc["headings"]:
            if any(w in h["text"].lower() for w in SECTION_WORDS["license"]):
                section = h
                break
        claim, claim_line = None, None
        if section:
            lines = doc["lines"][section["line"]:section["line"] + 8]
            for offset, l in enumerate(lines):
                if re.match(r"^\s{0,3}#", l):
                    break
                found = license_from_words(l)
                if found:
                    claim, claim_line = found, section["line"] + offset + 1
                    break
        else:
            for number, l in doc["prose"]:
                if re.search(r"(?i)licen[cs]ed under|license:\s", l):
                    claim, claim_line = license_from_words(l), number
                    break
        if not lic.get("file"):
            if claim:
                self.add(WRONG, "license", claim_line, claim, "README names a license but there is no LICENSE file")
            else:
                self.add(MISSING, "license", 0, "LICENSE", "no LICENSE file and no license section; ask the user")
            return
        if not section and not claim:
            self.add(MISSING, "license", 0, "License section", "{} is {} but the README does not say so".format(lic["file"], detected))
            return
        if not claim:
            self.add(UNVERIFIED, "license", section["line"], section["text"], "license section names no known license")
        elif detected == "unknown":
            self.add(UNVERIFIED, "license", claim_line, claim, "{} is not a recognised license text".format(lic["file"]))
        elif same_license(claim, detected):
            self.add(OK, "license", claim_line, claim, "matches {}".format(lic["file"]))
        else:
            self.add(WRONG, "license", claim_line, claim, "{} is {}".format(lic["file"], detected))
        for source in ("pyproject", "package.json"):
            declared = lic.get(source)
            if declared and detected not in (None, "unknown") and not same_license(str(declared), detected):
                self.add(WRONG, "license", 0, "{} license".format(source),
                         "{} declares {} but {} is {}".format(source, declared, lic["file"], detected))

    def check_sections(self, doc, text):
        titles = [h["text"].lower() for h in doc["headings"]]

        def has(key):
            return any(any(re.search(r"(^|\W){}($|\W)".format(re.escape(w)), t) for w in SECTION_WORDS[key])
                       for t in titles)
        if not any(h["level"] == 1 for h in doc["headings"]) and not re.match(r"^\S.*\n=+\s*$", text):
            self.add(MISSING, "section", 1, "title", "no level-1 title")
        commands = any(b["lang"] in SHELL_LANGS for b in doc["blocks"])
        if not has("install") and not re.search(r"(?i)\b(pip install|npm (ci|install)|git clone|docker build)", text):
            self.add(MISSING, "section", 0, "Install", "no install or quick start instructions")
        if not has("usage") and not commands:
            self.add(MISSING, "section", 0, "Usage", "no usage section or command examples")
        tests = self.facts["tests"]
        if tests.get("files") and not has("tests"):
            mentioned = any(c.split()[-1] in text or c in text for c in tests.get("commands", []))
            if not mentioned:
                self.add(MISSING, "section", 0, "Tests", "the repo has tests ({}) but the README does not say how to run them".format(
                    ", ".join(tests.get("commands", [])) or "command unknown"))
        code_env = {k: v for k, v in self.facts["env"].items() if not v["tests_only"]}
        examples = set()
        for names in self.facts["env_examples"].values():
            examples.update(names)
        mentions_example = any(re.search(re.escape(f), text) for f in self.facts["env_examples"])
        for name, entry in code_env.items():
            if entry["required"] and not re.search(r"\b{}\b".format(re.escape(name)), text) and not mentions_example:
                self.add(MISSING, "env", 0, name, "required by {} but not documented".format(entry["where"][0]))
        documented = {n for n in code_env if re.search(r"\b{}\b".format(re.escape(n)), text)}
        if (code_env or examples) and not documented and not mentions_example and not has("configuration"):
            self.add(MISSING, "section", 0, "Configuration", "the code reads environment variables ({}) but the README documents none".format(
                ", ".join(sorted(code_env)[:6])))
        self.undocumented_env = sorted(
            n for n in set(code_env) | examples if not re.search(r"\b{}\b".format(re.escape(n)), text))

    def check_blocks(self, doc):
        state = {"cwd": ""}
        for block in doc["blocks"]:
            if not block["lang"]:
                self.add(STYLE, "code-block", block["start"], "```", "code block without a language tag")
            if block["lang"] in SHELL_LANGS:
                for number, text, windows in command_lines(block):
                    self.check_command(number, text, windows, state)
            elif block["lang"] in TEXT_LANGS:
                self.check_tree(block)
                for number, raw in block["lines"]:
                    line = raw.strip()
                    if re.match(r"^/[a-z][\w\-]*(\s|$)", line):
                        self.check_slash(number, line.split("#")[0].strip())
                    elif line and (PYTHON_BIN.match(line.split()[0]) or line.split()[0] in ("pip", "npm", "git", "make")):
                        self.check_command(number, strip_comment(line), False, state)
            elif block["lang"] in ("python", "py", "pycon"):
                src = "\n".join(re.sub(r"^(>>> |\.\.\. )", "", l) for _, l in block["lines"]
                                if block["lang"] != "pycon" or l.startswith((">>>", "...")))
                try:
                    ast.parse(src)
                except SyntaxError as exc:
                    self.add(WRONG, "example", block["start"] + (exc.lineno or 0), "python block",
                             "does not parse: {}".format(exc.msg))
            elif block["lang"] == "json":
                try:
                    json.loads("\n".join(l for _, l in block["lines"]))
                except ValueError as exc:
                    if not re.search(r"//|\.\.\.|<", "\n".join(l for _, l in block["lines"])):
                        self.add(WRONG, "example", block["start"], "json block", "invalid JSON: {}".format(exc))

    def run(self, text):
        doc = parse_markdown(text)
        self.check_blocks(doc)
        self.check_inline(doc)
        self.check_links(doc)
        self.check_tables(doc)
        self.check_required(doc)
        self.check_versions(doc)
        self.check_license(doc)
        self.check_sections(doc, text)
        return doc


def walk_imports(tree):
    """Yield (import node, inside a try block)."""
    stack = [(tree, False)]
    while stack:
        node, guarded = stack.pop()
        for child in ast.iter_child_nodes(node):
            g = guarded or isinstance(node, ast.Try)
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                yield child, g
            stack.append((child, g))


def norm_url(url):
    url = url.strip().lower()
    url = re.sub(r"^git@([^:]+):", r"\1/", url)
    url = re.sub(r"^[a-z+]+://(?:[^@/]+@)?", "", url)
    return re.sub(r"\.git$", "", url.rstrip("/"))


def find_readme(repo):
    for name in README_NAMES:
        for rel in repo.files:
            if rel.lower() == name.lower():
                return rel
    return None


def verdict_for(counts, readme_found):
    if not readme_found or counts[WRONG]:
        return "BLOCK"
    if counts[MISSING] or counts[UNVERIFIED]:
        return "WARN"
    return "CLEAN"


# ---------------------------------------------------------------- sandbox and --run-help

def make_sandbox(repo, dest=None):
    if dest:
        dest = os.path.abspath(dest)
        if (dest + os.sep).startswith(repo.root + os.sep):
            raise ValueError("sandbox must be outside the repository")
        os.makedirs(dest, exist_ok=True)
    else:
        dest = tempfile.mkdtemp(prefix="readmegen-")
    target = os.path.join(dest, repo.name)
    for rel in repo.files:
        src = os.path.join(repo.root, rel)
        dst = os.path.join(target, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            shutil.copy2(src, dst, follow_symlinks=False)
        except OSError:
            continue
    return target


def run_help(repo, auditor):
    calls = {}
    for line, rel, args in auditor.cli_calls:
        info = auditor.facts["cli"][rel]
        sub = next((a for a in args if a in info["subcommands"]), None)
        calls.setdefault((rel, sub), []).append((line, [a.split("=", 1)[0] for a in args if a.startswith("--")]))
    if not calls:
        return
    sandbox = make_sandbox(repo)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for name, entry in auditor.facts["env"].items():
        if entry["required"] and name not in env:
            env[name] = "readmegen-placeholder"  # lets --help run when import-time code reads a required var
    try:
        for (rel, sub), uses in sorted(calls.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
            cmd = [sys.executable, os.path.join(sandbox, rel)] + ([sub] if sub else []) + ["--help"]
            shown = "python {}{} --help".format(rel, " " + sub if sub else "")
            try:
                out = subprocess.run(cmd, cwd=sandbox, capture_output=True, timeout=30, env=env, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                auditor.add(UNVERIFIED, "run", uses[0][0], shown, "could not run: {}".format(exc))
                continue
            text = (out.stdout + out.stderr).decode("utf-8", errors="replace")
            if out.returncode != 0:
                last = text.strip().splitlines()[-1] if text.strip() else "exit {}".format(out.returncode)
                auditor.add(UNVERIFIED, "run", uses[0][0], shown, "failed in a sandbox copy: {}".format(last[:160]))
                continue
            auditor.add(OK, "run", uses[0][0], shown, "ran in a sandbox copy, exit 0")
            for line, flags in uses:
                for flag in flags:
                    known = flag in auditor.facts["cli"][rel]["flags"]  # unknown flags are already reported
                    if known and flag != "--help" and flag not in text:
                        auditor.add(WRONG, "run", line, flag, "not in the --help output of {}".format(rel))
    finally:
        shutil.rmtree(os.path.dirname(sandbox), ignore_errors=True)


# ---------------------------------------------------------------- CLI

def audit(repo, readme_rel=None, do_run=False, draft=None):
    """Audit the README, or a draft file stored anywhere that will become `readme_rel`."""
    facts = collect_facts(repo)
    if readme_rel:
        readme_rel = readme_rel.replace("\\", "/")
        if os.path.isabs(readme_rel):
            readme_rel = os.path.relpath(readme_rel, repo.root).replace("\\", "/")
    readme_rel = readme_rel or find_readme(repo) or ("README.md" if draft else None)
    result = {"readme": readme_rel, "items": [], "facts": facts, "draft": draft}
    if draft:
        with open(draft, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    elif readme_rel and os.path.isfile(os.path.join(repo.root, readme_rel)):
        text = repo.text(readme_rel) or ""
    else:
        text = None
    if text is None:
        result["items"] = [{"status": MISSING, "kind": "readme", "line": 0, "text": "README", "detail": "no README found"}]
        counts = {MISSING: 1, WRONG: 0, UNVERIFIED: 0, STYLE: 0, NOTE: 0, OK: 0, INFO: 0}
        result.update(verdict="BLOCK", counts=counts, readme=None, undocumented_env=[])
        return result
    auditor = Auditor(repo, facts, readme_rel)
    auditor.undocumented_env = []
    if readme_rel.lower().endswith((".rst", ".txt")) or "." not in readme_rel.rsplit("/", 1)[-1]:
        auditor.add(UNVERIFIED, "readme", 0, readme_rel, "not Markdown; only sections, versions and license were checked")
        doc = parse_markdown(text)
        auditor.check_versions(doc)
        auditor.check_license(doc)
    else:
        auditor.run(text)
        if do_run:
            run_help(repo, auditor)
    items = auditor.items
    counts = {s: sum(1 for i in items if i["status"] == s) for s in (MISSING, WRONG, UNVERIFIED, STYLE, NOTE, OK, INFO)}
    result.update(items=items, counts=counts, verdict=verdict_for(counts, True),
                  undocumented_env=auditor.undocumented_env or [])
    return result


def print_audit(result, verbose):
    order = {WRONG: 0, MISSING: 1, UNVERIFIED: 2, NOTE: 3, STYLE: 4, OK: 5, INFO: 6}
    readme = result["readme"] or "README"
    for item in sorted(result["items"], key=lambda i: (order[i["status"]], i["line"])):
        if item["status"] in (OK, INFO) and not verbose:
            continue
        where = "{}:{}".format(readme, item["line"]) if item["line"] else readme
        print("[{}] {:<13} {:<16} {}  -- {}".format(item["status"].upper(), item["kind"], where,
                                                   item["text"][:90], item["detail"]))
    if result.get("undocumented_env"):
        print("env vars in code or env examples but not in the README: {}".format(", ".join(result["undocumented_env"][:20])))
    c = result["counts"]
    print("checked: {} ok, {} notes, {} style".format(c[OK], c[NOTE], c[STYLE]))
    print("READMEGEN: {} missing={} wrong={} unverified={}".format(result["verdict"], c[MISSING], c[WRONG], c[UNVERIFIED]))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect README facts from a repository and audit a README against the code.")
    sub = parser.add_subparsers(dest="command")
    p_facts = sub.add_parser("facts", help="print repository facts as JSON")
    p_facts.add_argument("path", nargs="?", default=".")
    p_audit = sub.add_parser("audit", help="check README claims against the code")
    p_audit.add_argument("path", nargs="?", default=".")
    p_audit.add_argument("--readme", help="README path relative to the repository (default: auto-detect)")
    p_audit.add_argument("--json", action="store_true", help="print the full result as JSON")
    p_audit.add_argument("--draft", help="audit this file (stored anywhere) as if it were the README")
    p_audit.add_argument("--run-help", action="store_true", help="run --help of repository CLIs in a temporary copy")
    p_audit.add_argument("--verbose", action="store_true", help="also print verified claims")
    p_box = sub.add_parser("sandbox", help="copy the published files to a temporary directory")
    p_box.add_argument("path", nargs="?", default=".")
    p_box.add_argument("--dest", help="parent directory for the copy (must be outside the repository)")
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 3
    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        print("readmegen: not a directory: {}".format(root), file=sys.stderr)
        return 3
    repo = Repo(root)
    if args.command == "facts":
        print(json.dumps(collect_facts(repo), indent=2, ensure_ascii=False, default=sorted))
        return 0
    if args.command == "sandbox":
        try:
            print(make_sandbox(repo, args.dest))
        except ValueError as exc:
            print("readmegen: {}".format(exc), file=sys.stderr)
            return 3
        return 0
    if args.draft and not os.path.isfile(args.draft):
        print("readmegen: draft not found: {}".format(args.draft), file=sys.stderr)
        return 3
    result = audit(repo, args.readme, args.run_help, args.draft)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=sorted))
    else:
        print_audit(result, args.verbose)
    return {"CLEAN": 0, "WARN": 1, "BLOCK": 2}[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
