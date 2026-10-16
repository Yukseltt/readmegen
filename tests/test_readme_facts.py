"""Tests for scripts/readme_facts.py. Every test builds a small temporary repository."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import readme_facts as rf  # noqa: E402

MIT = "MIT License\n\nCopyright (c) 2026 Example\n\nPermission is hereby granted, free of charge, to any person\n"
APACHE = "Apache License\nVersion 2.0, January 2004\n"

CLI = '''"""Tool. Python 3.8+."""
import argparse
import os

TOKEN = os.environ["APP_TOKEN"]
LEVEL = os.environ.get("APP_LEVEL") or "info"
RETRIES = int(os.getenv("APP_RETRIES", 3))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("-o", "--output")
    return parser.parse_args(argv)


if __name__ == "__main__":
    main()
'''

GOOD_README = '''# tool

**Prints a report of a folder.**

## Install

```bash
pip install -r requirements.txt
```

## Usage

```bash
python3 cli.py . --json
python3 cli.py . -o out.txt
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `APP_TOKEN` | none | required token |
| `APP_LEVEL` | `info` | log level |
| `APP_RETRIES` | 3 | retries |

Requires Python 3.8+. See [the guide](docs/guide.md#setup).

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT
'''


class Repo:
    def __init__(self, git=False, name=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, name) if name else self.tmp.name
        os.makedirs(self.root, exist_ok=True)
        self.git = git
        if git:
            self.sh("init", "-q")
            self.sh("config", "user.email", "dev@example.com")
            self.sh("config", "user.name", "dev")

    def sh(self, *args):
        subprocess.run(["git", "-C", self.root] + list(args), check=True, capture_output=True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path) or self.root, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def snapshot(self):
        out = {}
        for dirpath, _, files in os.walk(self.root):
            for name in files:
                path = os.path.join(dirpath, name)
                out[os.path.relpath(path, self.root)] = os.path.getmtime(path)
        return out

    def close(self):
        self.tmp.cleanup()


def audit(root, *extra):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = rf.main(["audit", root, "--json"] + list(extra))
    return code, json.loads(buf.getvalue())


def facts(root):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rf.main(["facts", root])
    return json.loads(buf.getvalue())


def items(result, status, kind=None):
    return [i for i in result["items"] if i["status"] == status and (kind is None or i["kind"] == kind)]


def base_repo(**kw):
    repo = Repo(**kw)
    repo.write("cli.py", CLI)
    repo.write("requirements.txt", "requests==2.0\n")
    repo.write("LICENSE", MIT)
    repo.write("docs/guide.md", "# Guide\n\n## Setup\n\ntext\n")
    repo.write("tests/test_cli.py", "import unittest\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        pass\n")
    return repo


class FactsTests(unittest.TestCase):
    def test_python_project_facts(self):
        repo = base_repo()
        repo.write("pyproject.toml", '[project]\nname = "tool"\nrequires-python = ">=3.9"\n'
                   'dependencies = ["click>=8"]\n[project.scripts]\ntool = "cli:main"\n'
                   '[tool.pytest.ini_options]\naddopts = "-q"\n')
        repo.write(".env.example", "APP_TOKEN=\n# APP_LEVEL=info\n")
        try:
            f = facts(repo.root)
            self.assertEqual(f["python"]["min_declared"], "3.9")
            self.assertIn({"kind": "console_script", "name": "tool", "target": "cli:main"}, f["entry_points"])
            self.assertEqual(f["cli"]["cli.py"]["framework"], "argparse")
            self.assertTrue({"--json", "-o", "--output", "--help"} <= set(f["cli"]["cli.py"]["flags"]))
            self.assertTrue(f["env"]["APP_TOKEN"]["required"])
            self.assertFalse(f["env"]["APP_LEVEL"]["required"])
            self.assertEqual(f["env"]["APP_LEVEL"]["default"], "info")
            self.assertEqual(f["env"]["APP_RETRIES"]["default"], "3")
            self.assertEqual(f["env_examples"][".env.example"], ["APP_LEVEL", "APP_TOKEN"])
            self.assertEqual(f["license"]["detected"], "MIT")
            self.assertIn("python -m pytest", f["tests"]["commands"])
            self.assertIn("click", f["dependencies"])
        finally:
            repo.close()

    def test_node_project_facts(self):
        repo = Repo()
        repo.write("package.json", json.dumps({"name": "web", "scripts": {"test": "vitest run", "dev": "vite"},
                                               "engines": {"node": ">=20"}, "license": "MIT",
                                               "devDependencies": {"vitest": "1"}}))
        repo.write("src/app.ts", "const url = process.env.API_URL ?? 'http://localhost'\n"
                                 "const key = import.meta.env.VITE_KEY\n// process.env.COMMENTED\n")
        try:
            f = facts(repo.root)
            self.assertEqual(f["node"]["min_declared"], "20")
            self.assertEqual(f["scripts"]["package.json"]["dev"], "vite")
            self.assertIn("npm test", f["tests"]["commands"])
            self.assertIn("API_URL", f["env"])
            self.assertIn("VITE_KEY", f["env"])
            self.assertNotIn("COMMENTED", f["env"])
            self.assertEqual(f["languages"], {"TypeScript": 1})
        finally:
            repo.close()

    def test_secret_env_file_is_never_read(self):
        repo = base_repo()
        repo.write(".env", "ONLY_IN_DOTENV=supersecretvalue\n")
        try:
            dump = json.dumps(facts(repo.root))
            self.assertNotIn("ONLY_IN_DOTENV", dump)
            self.assertNotIn("supersecretvalue", dump)
        finally:
            repo.close()

    def test_unittest_guess_and_license_variants(self):
        repo = base_repo()
        repo.write("LICENSE", APACHE)
        try:
            f = facts(repo.root)
            self.assertEqual(f["tests"]["commands"], ["python -m unittest discover -s tests"])
            self.assertEqual(f["license"]["detected"], "Apache-2.0")
        finally:
            repo.close()

    def test_toml_fallback_parser(self):
        data = rf._toml_value('["a>=1", "b"]')
        self.assertEqual(data, ["a>=1", "b"])
        self.assertEqual(rf.min_version(">=3.8,<4"), "3.8")
        self.assertEqual(rf.min_version("^20.1"), "20.1")


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.repo = base_repo()

    def tearDown(self):
        self.repo.close()

    def test_accurate_readme_is_clean(self):
        self.repo.write("README.md", GOOD_README)
        code, result = audit(self.repo.root)
        self.assertEqual((code, result["verdict"]), (0, "CLEAN"),
                         [i for i in result["items"] if i["status"] not in ("ok", "info")])
        self.assertTrue(items(result, "ok", "default"))

    def test_no_readme_blocks(self):
        code, result = audit(self.repo.root)
        self.assertEqual((code, result["verdict"]), (2, "BLOCK"))
        self.assertEqual(result["counts"]["missing"], 1)

    def test_shell_loops_and_templated_clone_urls_are_not_findings(self):
        loop = ("```bash\nfor s in one two; do\n  git clone \"https://github.com/acme/$s.git\" \"$HOME/x/$s\"\ndone\n```\n\n"
                "```powershell\nforeach ($s in \"one\",\"two\") {\n  git clone \"https://github.com/acme/$s.git\"\n}\n```\n")
        repo = base_repo(git=True)
        try:
            repo.write("README.md", GOOD_README + "\n## Install all\n\n" + loop)
            repo.sh("remote", "add", "origin", "https://github.com/acme/tool.git")
            _, result = audit(repo.root)
        finally:
            repo.close()
        bad = [i for i in result["items"] if i["status"] in ("wrong", "unverified") and i["kind"] in ("command", "clone-url")]
        self.assertEqual(bad, [])

    def test_placeholder_text_is_not_parsed_as_flags(self):
        self.repo.write("README.md", GOOD_README.replace(
            "python3 cli.py . --json", "python3 cli.py . --json\npython3 cli.py <folder printed by --output>"))
        _, result = audit(self.repo.root)
        self.assertFalse([i for i in items(result, "wrong") if "--output>" in i["text"] or "printed" in i["text"]])

    def test_runtime_variables_set_in_commands_are_notes(self):
        self.repo.write("README.md", GOOD_README.replace(
            "python3 cli.py . --json", "python3 cli.py . --json\nPYTHONDONTWRITEBYTECODE=1 python3 cli.py .\nNOT_IN_CODE=1 python3 cli.py ."))
        _, result = audit(self.repo.root)
        wrong = {i["text"] for i in items(result, "wrong", "env")}
        self.assertNotIn("PYTHONDONTWRITEBYTECODE", wrong)
        self.assertIn("NOT_IN_CODE", wrong)

    def test_unknown_flag_and_missing_script_are_wrong(self):
        self.repo.write("README.md", GOOD_README.replace("python3 cli.py . --json", "python3 cli.py --format json\n"
                                                                                   "python3 tool.py --json"))
        code, result = audit(self.repo.root)
        self.assertEqual(code, 2)
        wrong = {i["text"] for i in items(result, "wrong")}
        self.assertIn("--format", wrong)
        self.assertTrue(any("tool.py" in t for t in wrong))

    def test_broken_link_and_anchor(self):
        self.repo.write("README.md", GOOD_README + "\n[a](docs/missing.md) [b](docs/guide.md#nope) [c](#tests) [d](#absent)\n")
        _, result = audit(self.repo.root)
        wrong = {i["text"] for i in items(result, "wrong")}
        self.assertEqual(wrong, {"docs/missing.md", "docs/guide.md#nope", "#absent"})

    def test_unicode_heading_slug(self):
        self.assertEqual(rf.github_slug("Öne çıkan özellikler"), "öne-çıkan-özellikler")
        self.assertEqual(rf.github_slug("Install `tool` (v2)!"), "install-tool-v2")

    def test_license_mismatch_blocks(self):
        self.repo.write("README.md", GOOD_README.replace("\nMIT\n", "\nApache 2.0\n"))
        code, result = audit(self.repo.root)
        self.assertEqual(code, 2)
        self.assertEqual(items(result, "wrong", "license")[0]["detail"], "LICENSE is MIT")

    def test_missing_license_section_warns(self):
        self.repo.write("README.md", GOOD_README.split("## License")[0])
        code, result = audit(self.repo.root)
        self.assertEqual(code, 1)
        self.assertTrue(items(result, "missing", "license"))

    def test_env_vars_unknown_wrong_and_required_missing(self):
        text = GOOD_README.replace("| `APP_TOKEN` | none | required token |\n", "| `APP_TOKN` | none | typo |\n")
        self.repo.write("README.md", text)
        _, result = audit(self.repo.root)
        self.assertIn("APP_TOKN", {i["text"] for i in items(result, "wrong", "env")})
        self.assertIn("APP_TOKEN", {i["text"] for i in items(result, "missing", "env")})

    def test_wrong_default_in_table(self):
        self.repo.write("README.md", GOOD_README.replace("| `APP_RETRIES` | 3 |", "| `APP_RETRIES` | 5 |"))
        _, result = audit(self.repo.root)
        self.assertEqual(items(result, "wrong", "default")[0]["text"], "APP_RETRIES = 5")

    def test_version_mismatch_with_declared_minimum(self):
        self.repo.write("pyproject.toml", '[project]\nname = "tool"\nrequires-python = ">=3.10"\n')
        self.repo.write("README.md", GOOD_README)
        _, result = audit(self.repo.root)
        self.assertIn("declared minimum is 3.10", items(result, "wrong", "version")[0]["detail"])

    def test_code_too_new_for_claimed_version(self):
        self.repo.write("newer.py", "import tomllib\n\nmatch 1:\n    case 1:\n        pass\n")
        self.repo.write("README.md", GOOD_README)
        _, result = audit(self.repo.root)
        detail = " ".join(i["detail"] for i in items(result, "wrong", "version"))
        self.assertIn("newer.py", detail)

    def test_guarded_import_is_fine(self):
        self.repo.write("compat.py", "try:\n    import tomllib\nexcept ImportError:\n    tomllib = None\n")
        self.repo.write("README.md", GOOD_README)
        _, result = audit(self.repo.root)
        self.assertFalse(items(result, "wrong", "version"))

    def test_unverified_version_when_nothing_states_it(self):
        self.repo.write("cli.py", CLI.replace("Python 3.8+.", ""))
        self.repo.write("README.md", GOOD_README)
        code, result = audit(self.repo.root)
        self.assertEqual(code, 1)
        self.assertTrue(items(result, "unverified", "version"))

    def test_untagged_block_is_style_only(self):
        self.repo.write("README.md", GOOD_README + "\n```\nsome output\n```\n")
        code, result = audit(self.repo.root)
        self.assertEqual(code, 0)
        self.assertEqual(len(items(result, "style", "code-block")), 1)

    def test_npm_scripts_and_lockfile(self):
        self.repo.write("web/package.json", json.dumps({"scripts": {"dev": "vite"}}))
        self.repo.write("README.md", GOOD_README + "\n```bash\nnpm --prefix web ci\nnpm --prefix web run dev\n"
                                                    "npm --prefix web run build\n```\n")
        _, result = audit(self.repo.root)
        wrong = {i["detail"] for i in items(result, "wrong", "command")}
        self.assertTrue(any("package-lock.json" in d for d in wrong))
        self.assertTrue(any("no script 'build'" in d for d in wrong))
        self.assertFalse(any("'dev'" in d for d in wrong))

    def test_tree_block_checks_nested_paths(self):
        tree = "\n```text\ncli.py        entry point\ndocs/\n  guide.md    guide\n  gone.md     removed\ntests/\n```\n"
        self.repo.write("README.md", GOOD_README + tree)
        _, result = audit(self.repo.root)
        self.assertEqual([i["detail"] for i in items(result, "wrong", "tree")], ["docs/gone.md does not exist"])

    def test_home_install_path_resolves_through_repo_name(self):
        repo = base_repo(name="tool")
        try:
            repo.write("README.md", GOOD_README + "\n```bash\npython3 ~/.claude/skills/tool/cli.py . --json\n"
                                                  "python3 ~/.claude/skills/tool/cli.py --nope\n```\n"
                                                  "\n```powershell\npy -3 \"$env:USERPROFILE\\.claude\\skills\\tool\\cli.py\" --json\n```\n")
            _, result = audit(repo.root)
            self.assertEqual([i["text"] for i in items(result, "wrong")], ["--nope"])
            self.assertEqual(len([i for i in items(result, "ok", "flag") if i["text"] == "--json"]), 3)
        finally:
            repo.close()

    def test_slash_command_must_match_skill(self):
        self.repo.write("SKILL.md", "---\nname: tool\ndescription: x\n---\n")
        self.repo.write("README.md", GOOD_README + "\n```text\n/tool run\n/tools\n```\n")
        _, result = audit(self.repo.root)
        self.assertEqual([i["text"] for i in items(result, "wrong", "slash-command")], ["/tools"])

    def test_ignored_file_link_is_wrong_and_runtime_path_is_note(self):
        repo = base_repo(git=True)
        try:
            repo.write(".gitignore", "data/\nlocal.md\n")
            repo.write("data/app.db", "x")
            repo.write("local.md", "private")
            repo.write("README.md", GOOD_README + "\nSee [notes](local.md). The database is `data/app.db`.\n")
            _, result = audit(repo.root)
            self.assertIn("local.md", {i["text"] for i in items(result, "wrong", "link")})
            self.assertIn("data/app.db", {i["text"] for i in items(result, "note", "path")})
        finally:
            repo.close()

    def test_clone_url_compared_with_remote(self):
        repo = base_repo(git=True, name="tool")
        try:
            repo.sh("remote", "add", "origin", "https://github.com/example/tool.git")
            repo.write("README.md", GOOD_README + "\n```bash\ngit clone https://github.com/example/tool.git\ncd tool\n"
                                                  "git clone git@github.com:other/tool.git\n```\n")
            _, result = audit(repo.root)
            self.assertEqual(len(items(result, "ok", "clone-url")), 1)
            self.assertEqual([i["text"] for i in items(result, "wrong", "clone-url")], ["git@github.com:other/tool.git"])
        finally:
            repo.close()

    def test_audit_and_run_help_leave_repo_untouched(self):
        self.repo.write("README.md", GOOD_README)
        before = self.repo.snapshot()
        code, result = audit(self.repo.root, "--run-help")
        self.assertEqual(code, 0, result["items"])
        self.assertTrue(items(result, "ok", "run"))
        self.assertEqual(self.repo.snapshot(), before)

    def test_run_help_failure_is_unverified(self):
        self.repo.write("cli.py", "import not_installed_dependency_xyz\n" + CLI)
        self.repo.write("README.md", GOOD_README)
        code, result = audit(self.repo.root, "--run-help")
        self.assertEqual(code, 1)
        self.assertIn("ModuleNotFoundError", items(result, "unverified", "run")[0]["detail"])

    def test_draft_outside_repo_is_checked_against_repo(self):
        draft_dir = tempfile.TemporaryDirectory()
        try:
            draft = os.path.join(draft_dir.name, "README.draft.md")
            with open(draft, "w", encoding="utf-8") as fh:
                fh.write(GOOD_README + "\n[gone](docs/gone.md)\n")
            code, result = audit(self.repo.root, "--draft", draft)
            self.assertEqual(code, 2)
            self.assertEqual([i["text"] for i in items(result, "wrong")], ["docs/gone.md"])
            self.assertFalse(os.path.exists(os.path.join(self.repo.root, "README.md")))
        finally:
            draft_dir.cleanup()

    def test_rst_readme_is_partially_checked(self):
        self.repo.write("README.rst", "Tool\n====\n\nLicense: MIT\n")
        code, result = audit(self.repo.root)
        self.assertEqual(code, 1)
        self.assertTrue(items(result, "unverified", "readme"))


class SandboxTests(unittest.TestCase):
    def test_sandbox_copies_only_published_files(self):
        repo = base_repo(git=True)
        try:
            repo.write(".gitignore", ".env\n")
            repo.write(".env", "KEY=value\n")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rf.main(["sandbox", repo.root])
            path = buf.getvalue().strip()
            try:
                self.assertTrue(os.path.isfile(os.path.join(path, "cli.py")))
                self.assertFalse(os.path.exists(os.path.join(path, ".env")))
                self.assertFalse(os.path.exists(os.path.join(path, ".git")))
            finally:
                import shutil
                shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        finally:
            repo.close()

    def test_sandbox_refuses_destination_inside_repo(self):
        repo = base_repo()
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rf.main(["sandbox", repo.root, "--dest", os.path.join(repo.root, "copy")])
            self.assertEqual(code, 3)
        finally:
            repo.close()


if __name__ == "__main__":
    unittest.main()
