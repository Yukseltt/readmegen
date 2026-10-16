# README writing rules

## Content

- Every sentence is backed by the code, a manifest, the LICENSE file, CI or a command
  that was run. If it is not, delete it or mark it `<!-- TODO(readmegen): ... -->`.
- Describe what the code does today, not the roadmap. Planned work goes in a clearly
  labelled section, if at all.
- Prefer real examples over descriptions: a real command and its real output beat a
  paragraph.
- Numbers (limits, defaults, timeouts, counts) are copied from the code. When the code
  changes often, name the constant or file instead of repeating the number.
- Versions: state a runtime version only if the repository declares, pins, enforces or
  states it. Otherwise leave a TODO or ask.
- Platforms: claim Windows/macOS/Linux only with evidence (CI matrix, platform code,
  a test run). Give PowerShell commands for Windows, not `cmd`, unless the project uses `cmd`.
- License: name exactly what the LICENSE file is. Never infer a license.
- Personal data: no real names, emails, local user paths (`/Users/<name>`) or private
  hostnames, unless the user asks (for example a team section in their own README).

## Style

- Short. A first-time reader should know what it is in one line and run it within the
  first screen.
- Plain, concrete words. Avoid: "blazing fast", "seamless", "powerful", "robust",
  "cutting-edge", "simply", "just", "easy" and similar claims nobody can check.
- No emojis in headings. No badges unless the service exists and works (CI workflow
  file present, package actually published, coverage actually uploaded).
- Every fenced code block has a language tag: `bash`, `powershell`, `python`, `json`,
  `text` for output and trees.
- One command per line in shell blocks. Comments only where they help (`# Windows: ...`).
- Relative links for files in the repository (`[guide](docs/guide.md)`), so they work on
  GitHub and in clones. Check that anchors match headings.
- Keep the existing README's language, tone and section order when updating. Do not
  translate unless asked.

## Updating an existing README

- Minimal diff: fix the wrong line, add the missing section. Keep everything that is
  correct, even if you would have written it differently.
- When a section is wrong in many places, rewrite that section only and say why.
- Show the diff and wait for approval before writing the file.

## TODO markers

Use HTML comments so they do not render, and so they are easy to find:

```markdown
<!-- TODO(readmegen): minimum Python version is not stated anywhere; confirm and add it -->
```

List every TODO in the report so the user can resolve them.
