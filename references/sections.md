# README section templates

Use only the sections that apply. Replace every `<...>` with a fact from the
repository, or with `<!-- TODO(readmegen): ... -->` when the fact is unknown.
Delete the guidance lines in italics.

## Title and value statement

```markdown
# <project name>

**<one sentence: what it is and who it is for>.**

<two to four sentences: the problem it solves and how. Concrete, no adjectives that
cannot be checked.>
```

*The name comes from the manifest (`pyproject.toml`, `package.json`), the SKILL.md
`name`, or the folder. The value statement comes from the code's own docstrings,
descriptions and what the entry points actually do.*

## What it does

```markdown
## What it does

1. <step or capability, as the code implements it>
2. <...>
```

*A numbered list for a pipeline, a table for a set of features or detection rules.
Every item must point to code that exists. Keep lists complete or say "for example".*

## Install

```markdown
## Install

Requires <runtime and version, only if declared, pinned, enforced or stated in the repo>.

macOS / Linux:

    ```bash
    git clone <origin remote URL>
    cd <folder>
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    ```

Windows (PowerShell):

    ```powershell
    git clone <origin remote URL>
    cd <folder>
    py -3 -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    ```
```

*Use the real install method from the manifests: `pip install -e .` only with a
pyproject/setup.py, `npm ci` only with a lock file, `docker build` only with a
Dockerfile. Show Windows only when the code works there (no POSIX-only calls, or CI
runs on Windows); otherwise say which platforms are supported. For skills, the install
is a clone into `~/.claude/skills/<name>` (PowerShell:
`"$env:USERPROFILE\.claude\skills\<name>"`).*

## Usage

```markdown
## Usage

    ```bash
    <real command with real flags>
    ```

<what it prints or produces>

Example output:

    ```text
    <output copied from a real run in the sandbox, shortened, secrets and personal data removed>
    ```
```

*Take commands from argparse/click definitions, npm scripts, make targets or the
Dockerfile CMD. Run them in the sandbox when cheap and copy the real output; do not
compose output by hand. For a skill, show the slash command and the triggers from the
SKILL.md description.*

## Configuration

```markdown
## Configuration

Settings are read from environment variables (<`.env` is loaded if the code uses dotenv>).
Copy `.env.example` to `.env` and fill in the values.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `<NAME>` | yes | | <from the code or .env.example comment> |
| `<NAME>` | no | `<code default>` | <...> |
```

*Required = read without a fallback, or listed by the validation code. The default
column must equal the code default exactly. Never write a real value.*

## Tests

```markdown
## Tests

    ```bash
    <test command that was run in the sandbox>
    ```
```

## Project structure

*Only for repositories where a newcomer would get lost. Every path must exist.*

```markdown
## Project structure

    ```text
    app/          <what lives here>
      api/        <...>
    tests/        <...>
    ```
```

## Limitations / known issues

*Only facts: open issues, TODOs in the code, unsupported platforms. Optional.*

## License

```markdown
## License

<SPDX name detected from the LICENSE file, for example MIT>
```

*If there is no LICENSE file, do not pick one. Ask the user, or write
`<!-- TODO(readmegen): add a LICENSE file and name it here -->`.*
