# readmegen

**README writing and auditing skill for Claude Code and other agents that read `SKILL.md`.**

A README written from memory drifts away from the code: a flag is renamed, a default
changes, a file moves, and the README keeps promising the old behaviour. `readmegen`
writes or updates a README from facts it finds in the repository, and checks every
claim in it against the code before you accept it.

It never invents features, versions or badges. What it cannot determine becomes a
marked TODO or a question, and it never overwrites your README without showing the
diff first.

## What it does

1. Collects facts from the repository: manifests, entry points, CLI flags and
   subcommands, npm scripts, make targets, Dockerfile, environment variables with
   their defaults, test commands, license, declared and pinned runtime versions, CI.
2. Audits an existing README line by line: commands, flags, file paths, relative links
   and anchors, project trees, env vars and table defaults, clone URLs, version and
   license claims, missing sections. Cheap commands (`--help`) run in a temporary copy,
   never in your repository.
3. Has the agent check what a regex cannot: numbers stated in prose (limits,
   thresholds, timeouts), feature lists, example output, test counts.
4. Fixes only what is wrong or missing and keeps your wording. A new README is drafted
   from section templates, in English unless you ask for another language.
5. Ends with a machine-readable verdict line that a pre-publish check can read.

## Install

The repository root is the skill folder.

macOS / Linux:

```bash
git clone https://github.com/Yukseltt/readmegen.git ~/.claude/skills/readmegen
```

Windows (PowerShell):

```powershell
git clone https://github.com/Yukseltt/readmegen.git "$env:USERPROFILE\.claude\skills\readmegen"
```

Requires Python 3.8+ and git. No other dependencies.

## Usage

In Claude Code:

```text
/readmegen
/readmegen check the README of ~/projects/my-app
/readmegen write a README for this repo in Turkish
```

It also triggers when you ask to write, update or check a README, or ask whether a
README is accurate.

The helper script also works on its own:

```bash
python3 ~/.claude/skills/readmegen/scripts/readme_facts.py facts .
python3 ~/.claude/skills/readmegen/scripts/readme_facts.py audit . --run-help
python3 ~/.claude/skills/readmegen/scripts/readme_facts.py audit . --draft /tmp/README.draft.md
python3 ~/.claude/skills/readmegen/scripts/readme_facts.py sandbox .
```

On Windows use `py -3` instead of `python3`.

- `facts` prints the repository facts as JSON.
- `audit` checks the README (or a `--draft` stored anywhere) against the code. Add
  `--json` for the full result, `--verbose` to also list verified claims.
- `sandbox` copies the published files (no `.git`, no git-ignored files such as `.env`)
  to a temporary directory and prints its path, so commands can be tried safely.

Example output for a small repository whose README has drifted:

```text
[WRONG] flag          README.md:7      --format  -- report.py defines no --format (has: --help, --json, --max-depth)
[WRONG] default       README.md:12     REPORT_LEVEL = debug  -- code default is info (report.py:5)
[WRONG] anchor        README.md:14     docs/usage.md#options  -- docs/usage.md has no heading #options
[WRONG] license       README.md:18     Apache-2.0  -- LICENSE is MIT
[UNVERIFIED] version       README.md:3      Python 3.10  -- repo shows stated 3.8 (report.py)
checked: 5 ok, 0 notes, 0 style
READMEGEN: BLOCK missing=0 wrong=4 unverified=1
```

Exit codes: `0` clean, `1` warn, `2` block, `3` error. The last line is
`READMEGEN: <verdict> missing=<n> wrong=<n> unverified=<n>`:

- **BLOCK**: no README, or it states something false (wrong command, flag, file, link,
  default or license).
- **WARN**: important sections missing or claims that could not be verified.
- **CLEAN**: accurate and complete.

The agent's report ends with the same line after it has triaged the findings and done
the checks the script cannot do.

## Field results

Read-only trial runs on three existing repositories:

| Target | Script | After the agent's semantic pass |
|---|---|---|
| Two small skill repositories | CLEAN; 4 code blocks without a language tag | CLEAN; one feature table omits three detection rules the scanner has |
| A job search backend (326-line README, not in English) | 117 claims verified, 0 wrong: install and test commands, npm scripts, 16 anchors, 13 env var defaults, the project tree | 3 stale numbers in prose (results per query, similarity thresholds, minimum listed score); one "required" variable that has a default in code; backend tests run in a temporary copy (1664 passed) |

The script catches structural drift. The stale numbers were found by the agent, by
looking up each constant in the code.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Files

- `SKILL.md`: the workflow the agent follows and the verdict contract
- `scripts/readme_facts.py`: fact collection, audit and sandbox (standard library only)
- `references/sections.md`: section templates
- `references/writing-rules.md`: content and style rules

## License

MIT
