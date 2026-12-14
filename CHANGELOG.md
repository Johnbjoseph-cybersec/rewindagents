# Changelog

All notable changes to rewindagents. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). While the major version is 0, a
minor version may change behaviour; every release is a git tag `vX.Y.Z` that equals `rewindagents.__version__`,
and only a published GitHub release publishes to PyPI (`.github/workflows/publish.yml` refuses a mismatched tag).

## [Unreleased]

### Added
- `-n` as the short form of `--dry-run` on `rewind`, `revert` and `gc`, as `undo`, `redo` and `rewind-to` already
  had (the undo preview tells you to rerun "without --dry-run (or -n)"). Tests: `tests/test_usable.py`.
- `replay --last N`: list only the session's last N steps (a long session printed every step); a first line says
  how many earlier steps were left out. `replay --json --last N` does the same. Tests: `tests/test_usable.py`.
- `.github/dependabot.yml`: weekly version-update pull requests for the GitHub Actions (pinned to commit SHAs,
  which never move by themselves) and for the VS Code extension's npm dependencies in `vscode/`. Tests:
  `tests/test_ci.py`.
- `blame FILE` / `blame FILE:LINE`: which recorded step wrote each line (or `before` the session, or `by hand`
  after it), with the commands to see that step (`replay --step N --diff`) and take it back alone
  (`revert N`). Rebuilt from the stored copies; a version an `undo` or `rewind` restored keeps its original
  authors. Tests: `tests/test_blame.py`.
- `undo [N]` / `undo --all`: take back the agent's last change (or last N) with no step number to work out.
  It counts only steps that changed a file, from where the files are now, so a repeated `undo` walks back
  through the agent's work instead of undoing the previous undo.
- `redo`: reverse the last `undo`, `rewind` or `rewind-to`.
- `mark NAME`, `marks`, `unmark NAME`, `rewind-to NAME`: named bookmarks in time, kept in
  `.rewindagents/marks.json`.
- `history FILE`: one file's timeline -- each step that created, modified or deleted it.
- `guard PATTERN...`, `guard --check`, `unguard PATTERN`: protected files (`.env`, `secrets/`, `*.pem`). The
  hook still never blocks; on a guarded change Claude Code shows the user a warning (`systemMessage`) and tells
  the agent (`additionalContext`); other agents get it on stderr, their stdout reply unchanged.
- `undo --only FILE` now takes back the agent's last change to that file (it used to count the last change
  overall, then restrict it to the file).
- All of these go through the same rewind checks (a hand edit is refused without `--force`; `--dry-run`).
  Tests: `tests/test_undo.py`, `tests/test_marks.py`, `tests/test_history.py`, `tests/test_guard.py`.

### Changed
- Behaviour change to a released exit code (README "Stability"): `gc --drop-pending-older-than DAYS` with DAYS
  under 1 now exits 2 instead of 1, as the README exit codes say for a value the command cannot use ("could not
  run as asked"); nothing is deleted, as before. Scripts that tested for 1 there should test for 2.
- `history` names files relative to the project in each step's summary.
- CI also runs the test suite on Linux with Python 3.10 (the floor `pyproject.toml` declares) and the newest 3.x,
  through `actions/setup-python` pinned to a commit SHA like the other actions. The three existing rows (and their
  required-check names) are unchanged. Tests: `tests/test_ci.py`.

### Fixed
- `undo` after `undo --only FILE` rolled other files back several steps at once. The --only undo moved the
  cursor for every file, so with steps 1 `a 1->2`, 2 `b 1->2`, 3 `a 2->3`, 4 `b 2->3`, `undo --only a.txt` then
  `undo` took b.txt from 3 to 1 (steps 2 and 4 as "the agent's last change"). A record made with `--only` now
  moves only the files it put back, so the next `undo` takes b.txt from 3 to 2. The report of an `--only` undo
  says `a.txt now as after step 2` instead of `now at step 2 of 4`, which was not true of the other files.
  Tests: `tests/test_undo.py`.
- `undo` right after `revert K` silently put step K's change back. It counted only the agent's own steps, so
  it aimed at the step before the agent's last change, which lies before the revert, and rewinding there undid
  the revert too (steps 1 `f.txt a->A`, 2 `g.txt`, 3 `f.txt h->H`, `revert 1`, `undo` left `A ... h`). Undo
  undoes the last action, and a revert is one: `undo` now reverses the revert itself (`undo the revert of step
  1`), `redo` re-applies it, and the next `undo` takes back the agent's step 3. Tests: `tests/test_undo.py`.
- `install` (unlike `init`) left the config file it created visible to git (`?? .claude/`), so the hook, which
  names this machine's Python, was easy to commit. Like `init`, it now lists a file it creates in this clone's
  `.git/info/exclude` and says so, and records it so `init --undo` may delete it later. A file git tracks is left
  as it is. Tests: `tests/test_usable.py`.
- `history FILE` and `blame FILE` read only the newest session. Each agent chat is a new session, so after a
  chat that only ran a command `history app.py` said the agent never touched a file it had changed twice, and
  `blame app.py:1` said no recorded step changed it. Without `--session` they now walk every session in log
  order; when the file's steps span more than one session each step is shown as `<session> step N`, and the
  `replay`/`revert`/`rewind` hints add `--session` when the step is not in the newest session. A file no session
  touched is reported `in any recorded session`; the pointer to the log's other sessions now appears only
  with `--session`. Tests: `tests/test_history.py`, `tests/test_blame.py`.
- `uninstall` said "not installed in .claude/settings.json; left unchanged", exit 0, when the file held a
  rewindagents hook from another Python (a deleted venv, a clone), which `status` reports as another rewindagents
  hook. It now names that hook, exits 1, and gives the command that removes any rewindagents hook from the file
  (`init --undo --agent NAME`, with `--global` for the user config; for any other file, to delete the entry).
  Tests: `tests/test_uninstall.py`.
- `guard` (or `mark`) run before the first recorded step created `.rewindagents/` without the `*` .gitignore
  the hook writes, so `git status` showed `?? .rewindagents/guard.json` and it could be committed. Both now
  create the store with that .gitignore. Tests: `tests/test_guard.py`.
- `install` and `uninstall` crashed with a Python traceback on an agent config of the wrong shape (`{"hooks": []}`,
  bad JSON, an event entry that is a string). They now print one line naming the file and the part that is wrong,
  say to fix the file or move it aside, exit 1, and leave the file as it was. Tests: `tests/test_uninstall.py`.
- `init` run in a subdirectory of a git repository installed the hook in that subdirectory without a word, while
  an agent started at the repository's top level reads its hooks there and so recorded nothing. `init` now prints
  a note naming the top level and `cd <top> && rewindagents init`; it still installs where it was run.
- `verify --head` took any string, so a truncated or mistyped hash (`verify --head abc`) reported `TAMPERED`,
  exit 1, blaming the log for a wrong argument. `--head` now needs the full 64-character hash `head` prints
  (either case); anything else exits 2 with that message and checks nothing, as the exit-code contract says for
  a command that could not run as asked. Tests: `tests/test_log.py`.
- `status` said `ok (another rewindagents hook, not tested by status)` and exited 0 for a rewindagents hook this
  install did not write, even when its Python no longer had rewindagents and the hook recorded nothing. When the
  command is recognisably a rewindagents hook (`[PYTHONPATH=DIR] PYTHON -m rewindagents hook [--agent NAME]`, or
  the `rewindagents` console script followed by `hook`), `status` now runs it as `--version` only (no shell, no
  stdin, 5 s timeout, in an empty temporary directory) and reports `FAILING`, exit 1, when that fails, with the
  fix (`init --undo --agent NAME`, then `init --yes`). Any other command is still reported and never run.
- After `init --global`, `status` in a project said "No agent config file in this project. To add the hook:
  rewindagents init", and following that added a second, project-level hook. When the project has no agent config
  of its own, `status` now also checks the user configs and shows each one that holds a rewindagents hook, marked
  `(global)` (for example `claude ok ~/.claude/settings.json (global)`), with `--global` in any fix it suggests.
- `guard /abs/path/.env` or `guard ../.env` stored the pattern as typed, but the hook compares paths relative
  to the project root, so it never matched and `guard --check` said nothing was changed. Such a pattern is now
  taken from the current directory and stored root-relative; a path outside the project or an empty pattern is
  refused with exit 2 and nothing is written. Globs are kept as typed. Tests: `tests/test_guard.py`.
- `install`, `uninstall`, `init` and `init --undo` rewrote every non-ASCII character in the agent's config file
  as a `\uXXXX` escape (`"echo café ✓"` became `"echo caf\u00e9 \u2713"`), so a hook or description in any
  language other than English came back unreadable. They are now written as they are (the file is UTF-8).
  Tests: `tests/test_uninstall.py`.
- `status` on an agent config it could not read (broken JSON) printed the stale-hook advice, "A stale hook records
  nothing. Fix: rewindagents init --yes", and `init --yes` then refused the same file. It now says the file cannot
  be read and to fix its JSON (line and column are on the line above) or move it aside before `init --yes`.
  Tests: `tests/test_status_log.py`.
- `install --help` and `uninstall --help` named the config file of Claude Code, Codex and Cursor only, though
  `--agent` also takes gemini, copilot, droid and qwen. The help is now built from the agent table, so it names
  every agent's file (Droid: `.factory/hooks.json` if it exists, else `.factory/settings.json`).
  Tests: `tests/test_usable.py`.
- `revert` and `rewind` (and `undo`, `redo`, `rewind-to`, `branch`) work out what to write before taking the
  store lock. A file changed in that gap (an agent still running, an editor saving) was overwritten with bytes
  computed from the older version, dropping the newer edit from the tree. The write phase now re-hashes every
  file the plan read, under the lock, and when one moved changes nothing, records nothing and exits 1 with
  `<file> changed while this revert was being worked out ...; run the same command again`.
  Tests: `tests/test_changed_meanwhile.py`.
- A second `redo` reversed the first one (undo, redo, redo put the files back to the undone state, still
  labelled "redo the last undo"), because a redo's own record looked like an undo. A redo is now recorded with
  `redo: true`; `redo` right after a redo says `nothing to redo -- the last undo was already redone` and exits 1.
  Older logs read as before. Tests: `tests/test_undo.py`.
- `init --undo` deleted any agent config left holding only `{}` after the hook came out, including one you had
  before `init` and one git tracks (`git status` then showed it deleted). `init` now records the config files it
  creates (`.rewindagents/init.json`, kept out of git), and `init --undo` deletes only those; a file that was
  there before, or that git tracks, is kept as it was. Tests: `tests/test_usable.py`.
- `guard` / `unguard` run in a subdirectory before anything was recorded wrote `sub/.rewindagents/guard.json`.
  The hook's walk up then stopped at `sub/`, so an agent working there recorded into a second log, and the
  hook at the project root never read that guard. With no log yet they now use the directory the hook will
  record into (an existing store above, else the git repository's top level, else `CLAUDE_PROJECT_DIR`) and
  print `project: <root>` when it is not the current directory. Tests: `tests/test_guard.py`.
- `export` built its default file name from the raw session id, which comes from the agent's hook payload: a
  `/` in it created directories and `../` wrote the page outside the `replay-` name, up and out of
  `.rewindagents/`. Characters outside `[A-Za-z0-9._-]` now become `_`, plus a short hash of the real id;
  plain ids (Claude Code's UUIDs) keep `replay-<session>.html`. `--out` is unchanged.
  Tests: `tests/test_export.py`.
- `history FILE` called a step that made a file larger than the 20 MB checkpoint limit `deleted` (the hook records
  such a file with no hash, which history took for an absent file); a big file the agent created read the same.
  They now read `changed (too big to checkpoint)` and `created (too big to checkpoint)`. Tests:
  `tests/test_history.py`.
- `rewind-to NAME` and `unmark NAME` with a name that matches no mark exit 1 (was 2), like every other name that
  matches nothing. An invalid `mark` name still exits 2. Tests: `tests/test_exit_codes.py`, `tests/test_marks.py`,
  `tests/test_gc.py`.
- README "After a bad run" said `rewind` and `revert` both refuse when they would overwrite a later change.
  `revert` merges: it keeps later edits to other lines and refuses only when a later change touched the same or
  adjacent lines. The paragraph now says so, and that `redo` reverses an `undo` or a `rewind`, not a `revert`; the
  docs page quotes the new sentences. Tests: `tests/test_readme_safety.py`.
- `history FILE` and `blame FILE` with no matching step now name the session they looked in (each agent chat is
  its own session), say how many other sessions the log has and give `rewindagents sessions --grep FILE` to find
  them. `history DIR` / `blame DIR` list the files under the directory that the session changed. `blame` no longer
  suggests `history FILE`, which had nothing to show either. Tests: `tests/test_history.py`,
  `tests/test_blame.py`.
- `ui` with nothing recorded printed a link and served an empty timeline; it now exits 2 with the same guidance as
  `replay` (add the hook with `rewindagents init`), without opening a port. Tests: `tests/test_ui.py`.
- `rewind-to MARK` rewound only the session the mark was made in. Each new agent chat is a new session, so after
  "mark, then let the agent work" in a new chat it said "nothing to put back -- the files already match" and
  left every change. It now takes back every step recorded after the mark in any session (marks keep the log
  position they were made at; older marks are placed by the log head they stored), with the same drift checks,
  as one step that `redo` reverses. Tests: `tests/test_marks.py`.
- `show` and the step lines of `sessions --grep` printed secrets (API keys, tokens) as recorded, while
  `replay` replaces them because terminal output gets pasted into issues and chats. Both now replace them by
  default, say on stderr how many, and take `--no-redact`. `--grep` still matches the recorded text.
  Tests: `tests/test_replay_redact.py`.
- `undo -n`, `redo -n` and `rewind-to NAME -n` exited 1 with no reason when a file had changed since (a hand
  edit); the real command then refused over it. The preview now prints the same WARNING block as
  `rewind --dry-run`: each such file, who changed it, and that a real run refuses unless you add `--force`.
  Tests: `tests/test_undo.py`, `tests/test_marks.py`.
- `mark NAME` with a name that was already a mark moved it with no word, so the first point was lost. It now
  refuses (exit 1) and names the step the mark holds; `mark --force NAME` moves it and says from where.
  `unmark` of an unknown name lists the marks, as `rewind-to` does. Tests: `tests/test_marks.py`.
- A damaged `.rewindagents/marks.json` or `guard.json` (bad JSON, wrong shape) read as empty, so the next `mark`
  or `guard` wrote a fresh file over the marks or patterns still in it, and `guard` said "nothing guarded yet"
  while the hook had stopped guarding. Every `mark`/`marks`/`unmark`/`rewind-to` and `guard`/`unguard`/`guard
  --check` now refuses with exit 1, names the file and changes nothing; `status` prints a WARNING line and exits
  1. The hook still never fails a tool call on it. Tests: `tests/test_marks.py`, `tests/test_guard.py`.
- `undo -n`, `redo -n` and `rewind-to NAME -n` told you to run the bare command "without --dry-run",
  dropping N, `--all`, `--only`, `--session`, `--force` and the mark name: `undo 3 -n` pointed at `undo`, which
  takes back one change, and `rewind-to NAME -n` at `rewind-to`, which does not parse. The hint now repeats every
  argument (shell-quoted, with `--log` when you gave one), so running it does what the preview showed.
  Tests: `tests/test_undo.py`, `tests/test_marks.py`.
- A `rewind`, `undo`, `redo`, `rewind-to`, `branch` or `revert` that could not write one of its files (a
  read-only directory, a full disk, a file another program holds) recorded itself first, put back some files and
  not others, and said only `Permission denied: .../.b.txt.rewindagents.tmp`. `undo` then said there was nothing
  to undo, and the retry was refused as if you had changed the file it failed to write. Now it is all or nothing:
  every new file is written beside the old one first, the files are swapped only when all are ready, and the
  step is recorded only when every swap worked; on any failure every file stays as it was, nothing is
  recorded, and the message names each file it could not write and why, so the same command works once that is
  fixed. File writes now also happen inside the store lock. Tests: `tests/test_apply_failure.py`.
- `undo`, `redo` and `guard --check` looked only at the session that wrote the last record. Each agent chat
  is a new session, so opening one that only read files or ran tests made `undo` say "nothing to undo" and
  `guard --check` say no guarded file changed. Without `--session` they now take the newest session that has
  something for them (a change still in place; for `redo`, an undo to reverse) and say so when it is not the
  newest: `(session X; the newest session, Y, changed no files that are still changed)`. Tests:
  `tests/test_undo.py`, `tests/test_guard.py`.
- After an editable install (`pip install -e .`) the next-step hints in `summary`, `revert`, `rewind`, `status`
  and `init` said `python3 -m rewindagents ...`, as if running from a bare clone. Run from a venv that is not
  activated, that command fails with "No module named rewindagents", including the "undo it with" line after a
  revert. They now name the `rewindagents` command pip wrote, found from the install's own `direct_url.json`
  record for this source tree (PEP 610).
- Test suite: `test_undo_hint_names_the_command_that_exists` failed when the suite ran from an editable install
  (`pip install -e .`): it pinned `hook.installed` but not `hook.editable`, and either one makes the hint say
  `rewindagents`. It now pins both.
- Test suite: `test_slow_regex_shapes_stay_fast` failed on a loaded machine (1.42 s against a 1.0 s wall-clock
  limit). It now records what each pattern is given and checks exactly that the secret patterns see only the last
  256 characters of a clipped value, with a wall-clock backstop measured against one pass over the same text.
- With no log yet, `undo`, `redo`, `mark`, `history` and `blame` printed `No such file or directory:
  .rewindagents/log.jsonl` and exited 1, `rewind-to NAME` said the mark did not exist, and `guard --check` exited
  0. They now exit 2 with the same guidance as `rewind` and `replay` (add the hook with `rewindagents init`), as
  the README exit codes say. `marks`, `unmark` and `guard` without `--check` still work before the first session.
  Tests: `tests/test_exit_codes.py`.
- Counts in `sessions` (`1 steps  1 files`), `export` and `bundle` / `import` (`1 steps`, `1 records`), `fork` and
  `rewind --dry-run` (`would change 1 files`) now agree with their noun (`1 step`, `1 file`), as `summary` and
  `undo` already did. Tests: `tests/test_usable.py`.

## [1.2.0] - 2026-11-18

The full test suite passes on Windows CI, five agent hooks are verified in live sessions on macOS, and Windows
becomes a normal CI row.

No change to the CLI, the exit codes, the hooks or the on-disk format.

### Added
- Live verification of the agent hooks (`harness/live/`, method in `docs/live-verification.md`). On 2026-11-18
  the harness drove each agent's real CLI in a scratch project: the Claude Code (2.1.294), Codex (0.170.0),
  Cursor (2026.11.17-f532c45), Gemini CLI (0.68.0) and Copilot CLI (1.0.114) hooks recorded a real tool call
  before and after, and `rewind 0 --dry-run` printed a restore plan (`VERIFIED_LIVE`). Droid (1.14.0) and Qwen
  Code (0.28.0) ran but, signed in with no model plan or API key, made no tool call (`RAN_NO_LOG`), so they are
  still tested with the documented payloads only. Evidence: `harness/live/evidence/*.json`.
- `tests/live_evidence.py`: the README, `agents.py` and the site's live-status sentences are checked against
  those evidence files in both directions (a `VERIFIED_LIVE` agent must be called verified live, with the
  date, and never "not yet live"; any other agent must be called not yet live and never live).

### Changed
- Windows status: README, docs page, homepage and `CONTRIBUTING.md` no longer say "Windows is not supported".
  They state what is known: the full test suite passes on windows-latest CI (run 44275227200 on `main` at 06a0c0d:
  `Ran 868 tests ... OK (skipped=38)`); the agent hooks were verified in live sessions on macOS, not yet on
  Windows; hook commands under PowerShell are untested (only Git Bash is); and a patch from `diff`,
  `replay --diff` or `compare --diff` saved with `>` on Windows gets CRLF line endings and will not
  `git apply`. The Windows CI job is a normal matrix row now (no `continue-on-error`).
- README, docs page and homepage: the live status per agent follows the evidence, with the setup a user needs:
  Gemini CLI and Copilot CLI run a project's hooks only in a trusted folder; Codex runs a project hook only
  after you review it once (`/hooks`) and loads project config only in a trusted project.
- Harness fixes found in the live run: stdin is closed for the agent (`codex exec` otherwise waits on it);
  Codex runs with `--trust`, `--dangerously-bypass-hook-trust` (the scratch project only) and
  `--skip-git-repo-check`, and `-s workspace-write` in place of the removed `--full-auto`; Gemini CLI runs with
  `GEMINI_CLI_TRUST_WORKSPACE=true` (`--skip-trust` skips project hooks); Copilot CLI runs with
  `--trust-folder`; the hard timeout per agent is 300 s instead of 120 s (Gemini API 503 retries pushed a passing
  run past 120 s).

### Fixed
- Windows: `bundle` recognises every spelling of the project directory the records use (backslashes,
  forward slashes, any letter case, a temp dir's 8.3 short name such as `C:\Users\RUNNER~1`). Before, only
  the resolved path counted, so `import` could leave recorded paths pointing at the source project and a
  later `rewind` wrote there. macOS and Linux spellings are matched exactly as before.
- Windows: the `export` page no longer shows the project's location inside step inputs, where JSON prints
  each `\` of `C:\proj` doubled. The page is written with `\n` line endings on every OS, so the byte count
  `export` reports is the file's size.
- Windows: `rewindagents init` with no input (`< NUL`, a CI job) shows the dry run instead of a `[y/N]` prompt
  that reads end of input as no. `isatty()` is true for the NUL device there; a console handle is now required.
- `init --yes` and `install` remove a stale Copilot hook whichever key it sits under (`bash` or
  `powershell`). A stale Windows-path hook under `bash` was reported replaced but stayed in the file.
- Each of the 87 test failures on windows-latest CI (run 44262918115) has a fix or a skip with a stated
  reason, listed one by one in `docs/windows.md`. The windows-latest job on `main` then passed.

### Security
- VS Code extension dev-only tooling upgraded to clear 17 Dependabot alerts (all development scope):
  vitest 1.6.1 -> 4.1.12 (drops tinypool and esbuild, vite 5.4.21 -> 8.3.8) and `@vscode/vsce` 2.32.0 -> 3.9.2
  (pinned exactly; markdown-it 12.3.2 -> 14.3.3, linkify-it 3.0.3 -> 5.0.2). No test or test config changed.
  The published extension has no runtime dependencies, so the .vsix contents are unaffected.

## [1.1.1] - 2026-11-18

No change to the CLI, the hooks or the on-disk format: this release is about where you can get it.

### Added
- Install routes: Homebrew (`brew install johnbjoseph-cybersec/rewindagents/rewindagents`, tap CI installs and
  tests the formula on macOS and Linux), npm (`npx rewindagents`, a launcher that installs the PyPI release
  into its own virtualenv), and the Claude Code plugin from this repository's own marketplace
  (`claude plugin marketplace add Johnbjoseph-cybersec/rewindagents`, then
  `claude plugin install rewindagents@rewindagents`).
- The VS Code extension is on the VS Code Marketplace as `rewindagents.rewindagents`.
- The site and the docs page list every install route.

### Changed
- The Claude Code plugin has run in a live Claude Code session (2026-11-18): its hook recorded an `rm`, the agent
  called the plugin's MCP tool, and `rewind` put the deleted files back. Evidence:
  `harness/live/evidence/claude-plugin.json`.

## [1.1.0] - 2026-11-18

### Added
- `rewindagents mcp`: a stdio MCP server (JSON-RPC 2.0, standard library only) with seven tools:
  `rewind_sessions`, `rewind_summary`, `rewind_diff`, `rewind_replay`, `rewind_preview` (read only) and
  `rewind_to_step`, `rewind_revert_step` (each needs `confirm: true` and refuses, never retries, where the
  CLI refuses). See `docs/mcp.md`.
- `--json` on `sessions`, `summary`, `diff`, `replay` and `rewind --dry-run`; output without `--json` is
  unchanged. See `docs/json-output.md`.
- A Claude Code plugin at `plugin/`: the MCP server, the hook and five slash commands. Passes
  `claude plugin validate`; not in a marketplace yet, not yet run in a live Claude Code session.
- A VS Code / Cursor extension at `vscode/` over the CLI's `--json` commands, no runtime npm dependencies.
  Not published to a marketplace yet, not yet run in a real VS Code window.
- A Homebrew formula and an npm shim at `packaging/`, both wrappers around the PyPI package; not published.
- `harness/live/`, a harness that drives a real agent in a scratch project and checks the recorded log.
  Run on 2026-11-18: Claude Code verified live; the other six agents were not installed, so their status is
  unchanged (tested with the documented payloads, not live).

### Fixed
- Windows: local fixes for most of the 101 failures the Windows CI job reported; the rest are listed in
  `docs/windows.md`. Windows is still not supported, and the Windows CI job stays experimental until it
  runs green.

## [1.0.0] - 2026-11-18

### Changed
- Stable release. Within 1.x the CLI commands and options documented in the README, the exit codes and the
  on-disk session log, store and bundle format stay compatible; breaking changes come only in 2.0, and a
  deprecation is announced here at least one minor release ahead. See "Stability" in the README.
- PyPI classifier `Development Status :: 5 - Production/Stable` (was `3 - Alpha`).
- README status: "stable" in place of "pre-release"; the limits are unchanged (Claude Code hook live-tested,
  the other six hooks tested with the documented payloads, not live; macOS and Linux only).

### Added
- README section "Stability".

## [0.0.9] - 2026-11-18

### Changed
- Install from PyPI: `pipx install rewindagents` (README, site and launch kit). The PyPI page for 0.0.8 still
  carried the "Not on PyPI yet" README; this release replaces it.
- README and site lead with the shell gap: "Your coding agent ran rm -rf. Take it back.", the demo GIF and a
  comparison with Claude Code's checkpoints on the first screen. Fork and compare is the second section.

### Added
- `CHANGELOG.md`.

## [0.0.8] - 2026-11-18

First release on PyPI.

### Added
- `revert K`: take back one step and keep every later step and hand edit.
- Daily-use CLI: `summary`, `replay N`, `init --agent`, `init --undo`; `status` proves recording by running each
  hook once in a scratch folder.
- The hook keeps a copy of each file as the step left it, not only its hash.
- Failed Claude Code tool calls are recorded.
- takeback-bench, an open benchmark for undoing what a coding agent did.
- PyPI release workflow with Trusted Publishing (no stored token).

### Fixed
- `rewind` puts back git-ignored files and the executable bit.
- Python bytecode is no longer reported as a change.
- A torn write no longer stops the recorder; `gc` frees space after one; `import` accepts a log whose only damage
  is a torn write.
- Windows groundwork: path spellings in bundle import, a nested-lock hang, a hook command form Windows hook shells
  run. Windows is still not supported.
- Hook files are kept out of git (`.git/info/exclude`).

## [0.0.7] - 2026-11-13

Pre-release, GitHub only.

### Added
- `fork` any recorded step and `compare` the runs (files, lines, and your own check).
- Hooks for seven agents: Claude Code, Codex, Cursor, Gemini CLI, Copilot CLI, Factory Droid, Qwen Code.

[1.2.0]: https://github.com/Johnbjoseph-cybersec/rewindagents/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/Johnbjoseph-cybersec/rewindagents/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/Johnbjoseph-cybersec/rewindagents/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Johnbjoseph-cybersec/rewindagents/compare/v0.0.9...v1.0.0
[0.0.9]: https://github.com/Johnbjoseph-cybersec/rewindagents/compare/v0.0.8...v0.0.9
[0.0.8]: https://github.com/Johnbjoseph-cybersec/rewindagents/compare/v0.0.7...v0.0.8
[0.0.7]: https://github.com/Johnbjoseph-cybersec/rewindagents/releases/tag/v0.0.7
