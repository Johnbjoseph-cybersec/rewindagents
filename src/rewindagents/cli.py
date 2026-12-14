"""rewindagents command line: init, status, record, verify, head, show, hook, install, uninstall, replay, diff,
undo, redo, rewind, revert, branch, fork, compare, export, sessions, bundle, import, gc."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
from pathlib import Path

from . import __version__, agents, bundle, export, gc, hook, jsonout, log, project, rewind, runs, sessions
from . import diff as diffs, init as setup, revert as reverts, summary as summaries


def _agent_files() -> str:
    """Each agent's project config file, from agents.AGENTS, so the install/uninstall help names every agent."""
    return ", ".join(f"{n}: {a.prefer} if it exists, else {a.settings}" if a.prefer else f"{n}: {a.settings}"
                     for n, a in agents.AGENTS.items())


def _other_hooks(agent: str, target) -> list[str]:
    """The rewindagents hook commands in the file other than the one this install writes."""
    mine = hook.hook_command(agent)
    try:
        have = agents.commands_in(agents.AGENTS[agent], target) if Path(target).is_file() else {}
    except (ValueError, OSError):
        return []
    return sorted({c for cmds in have.values() for c in cmds if hook.ours(c) and c != mine})


def _remove_any_hook(agent: str, target) -> str:
    """How to take out every rewindagents hook (any interpreter) from this file: `init --undo` when it is the
    file init manages for the project or the user, else by hand."""
    t, cwd = Path(target).resolve(), Path.cwd().resolve()
    try:
        home = Path.home()
    except RuntimeError:
        home = None
    if t == setup.target(agent, cwd, home, False).resolve():
        return f"To remove any rewindagents hook from it: {invocation()} init --undo --agent {agent}"
    g = setup.target(agent, cwd, home, True)
    if g is not None and t == g.resolve():
        return f"To remove any rewindagents hook from it: {invocation()} init --undo --global --agent {agent}"
    return "To remove it, delete that entry from the file."


def invocation() -> str:
    """How the user runs us: the console command once installed, the module from a clone."""
    return hook.invocation()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="rewindagents",
        description="The flight recorder for coding agents: see exactly what your agent did, and take back any "
                    "part of it. Start with `rewindagents init`. Went wrong? `rewindagents undo` puts the last "
                    "change back (`undo N` the last N, `redo` reverses it) -- no step numbers to work out. Then "
                    "`summary`, `replay`, `diff N`, `rewind N [--only PATH]`, `revert K` (take back step K alone, "
                    "keep everything after it) for finer control.",
        epilog="Exit codes: 0 done; 1 it ran but something was not done or does not check out (a file a rewind "
               "could not put back or refused to overwrite, a log that does not verify); 2 it could not run as "
               "asked (an option it cannot parse, a step number the session does not have, or no log yet). A --session, "
               "run, --name or --dir that matches nothing, is taken or is not allowed exits 1 and says why.")
    ap.add_argument("--version", action="version", version=f"rewindagents {__version__}")
    ap.add_argument("--log", help="log file (default: .rewindagents/log.jsonl here, or in the nearest parent "
                                  "directory that has one, as git finds a repository)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("mcp", help="run an MCP server over stdio (newline-delimited JSON-RPC on stdin/stdout, "
                               "seven tools); runs until stdin ends, then exits 0")
    r = sub.add_parser("record", help="append one tool call, read as JSON from stdin")
    r.add_argument("--session", required=True)
    v = sub.add_parser("verify", help="check the hash chain")
    v.add_argument("--head", help="pinned head hash; also catches records cut from the end")
    sub.add_parser("head", help="print the current head hash")
    s = sub.add_parser("show", help="print recorded calls")
    s.add_argument("--session")
    s.add_argument("--no-redact", action="store_true",
                   help="print secrets (API keys, tokens, private keys, .env values) as recorded; by default "
                        "they are replaced, as in replay")
    hk = sub.add_parser("hook", help="hook entry point (reads the agent's hook JSON on stdin; never blocks)")
    hk.add_argument("--agent", choices=sorted(agents.AGENTS), default=agents.DEFAULT,
                    help="which agent is calling (default: %(default)s)")
    i = sub.add_parser("install", help="add the hook to an agent's config file")
    i.add_argument("--agent", choices=sorted(agents.AGENTS), default=agents.DEFAULT,
                   help=f"{_agent_files()} (default: %(default)s)")
    i.add_argument("--settings", help="config file to write (default: the agent's file in the current project)")
    un = sub.add_parser("uninstall", help="remove the hook `install` wrote; other hooks and the recorded history stay")
    un.add_argument("--agent", choices=sorted(agents.AGENTS), default=agents.DEFAULT,
                    help=f"{_agent_files()} (default: %(default)s)")
    un.add_argument("--settings", help="config file to change (default: the agent's file in the current project)")
    sm = sub.add_parser("summary", help="what the agent just did: each file it created, changed or deleted (lines "
                                        "added and removed, which steps), and the commands that take it back")
    sm.add_argument("--session", help="default: the session that wrote the last record")
    sm.add_argument("--json", action="store_true",
                    help="print one JSON object instead (format rewindagents-summary): every step, its actor "
                         "and the files it touched")
    rp = sub.add_parser("replay", help="list a session's steps, or show one step in full (replay N)")
    rp.add_argument("n", nargs="?", type=int, metavar="STEP", help="show this step's full input, checkpoints and "
                                                                    "result (same as --step)")
    rp.add_argument("--session", help="default: the session that wrote the last record")
    rp.add_argument("--step", type=int, help="show this step's full input, checkpoints and result")
    rp.add_argument("--last", type=_positive, metavar="N", help="list only the session's last N steps")
    rp.add_argument("--diff", action="store_true",
                    help="with --step N: what step N itself changed, as a unified diff per file (before the step "
                         "-> right after it)")
    rp.add_argument("--no-redact", action="store_true",
                    help="show secrets (API keys, tokens, private keys, .env values) as recorded; by default they "
                         "are replaced, as in export")
    rp.add_argument("--json", action="store_true",
                    help="print one JSON object instead (format rewindagents-replay): the session's steps (or "
                         "just the one named by N / --step), each with its result; not with --diff. Secrets in "
                         "a step's result are replaced unless --no-redact")
    rw = sub.add_parser("rewind", help="put the files back the way they were right after step N")
    rw.add_argument("step", type=int, help="step number from `replay` (0 = before the first step)")
    rw.add_argument("--session", help="default: the session that wrote the last record")
    rw.add_argument("-n", "--dry-run", action="store_true", help="print what would change, change nothing")
    rw.add_argument("--only", action="append", metavar="PATH",
                    help="put back only this file (or the files under this directory); repeat for more")
    rw.add_argument("--force", action="store_true",
                    help="rewind even when a file changed after the steps it takes back (by hand or another "
                         "session); those bytes are kept as a step, so the rewind can be undone")
    rw.add_argument("--json", action="store_true",
                    help="with --dry-run: print the plan as one JSON object instead (format "
                         "rewindagents-rewind-plan); needs --dry-run (a real rewind is not printed as JSON on "
                         "the CLI -- the MCP tool rewind_to_step does that, and it needs confirm:true)")
    rv = sub.add_parser("revert", help="take back step K alone and keep every later step and hand edit: a three-way "
                                       "merge per file; on a conflict nothing changes (exit 1)")
    rv.add_argument("step", type=int, help="step number from `replay`")
    rv.add_argument("--session", help="default: the session that wrote the last record")
    rv.add_argument("-n", "--dry-run", action="store_true", help="print what would change, change nothing")
    dfp = sub.add_parser("diff", help="show what `rewind N` would change, as a unified diff (now -> step N)")
    dfp.add_argument("step", type=int, help="step number from `replay` (0 = before the first step)")
    dfp.add_argument("paths", nargs="*", metavar="PATH", help="only these files (or the files under these directories)")
    dfp.add_argument("--session", help="default: the session that wrote the last record")
    dfp.add_argument("--json", action="store_true",
                     help="print one JSON object instead (format rewindagents-diff): one entry per file, with "
                          "its change (created, modified or deleted) and its unified diff")
    ud = sub.add_parser("undo", help="undo the agent's last change, or the last N: put every file back the "
                                     "way it was before it. No step numbers to work out. `redo` reverses it")
    ud.add_argument("steps", nargs="?", type=int, default=1, metavar="N",
                    help="how many of the agent's most recent change-steps to take back (default 1)")
    ud.add_argument("--all", action="store_true",
                    help="take back everything the agent changed, back to before its first change")
    ud.add_argument("--session", help="default: the newest session with a change still in place")
    ud.add_argument("--only", action="append", metavar="PATH",
                    help="undo only this file (or the files under this directory); repeat for more")
    ud.add_argument("-n", "--dry-run", action="store_true", help="show what undo would put back, change nothing")
    ud.add_argument("--force", action="store_true",
                    help="undo even over a file you changed by hand after the agent (your bytes are kept as a "
                         "step, so the undo can itself be reversed with `redo`)")
    rd = sub.add_parser("redo", help="reverse the last `undo` / `rewind` / `rewind-to`: restore what it took back")
    rd.add_argument("--session", help="default: the newest session whose last step is an undo")
    rd.add_argument("-n", "--dry-run", action="store_true", help="show what redo would restore, change nothing")
    rd.add_argument("--force", action="store_true", help="redo even over a file you changed by hand since")
    mk = sub.add_parser("mark", help="bookmark the point in time you are at now with a name, to jump back to "
                                     "later (`rewind-to NAME`) -- drop one before you let an agent do something risky")
    mk.add_argument("name", help="a label: letters, digits, '.', '_' or '-' (not a bare number)")
    mk.add_argument("--session", help="default: the session that wrote the last record")
    mk.add_argument("--force", action="store_true",
                    help="move an existing mark of that name to this point (without it, an existing name is "
                         "refused)")
    sub.add_parser("marks", help="list your bookmarks: name, when made, and the step and session each points at")
    um = sub.add_parser("unmark", help="delete a bookmark (the recorded history is untouched)")
    um.add_argument("name", help="a mark name from `marks`")
    rt = sub.add_parser("rewind-to", help="jump back to a bookmark: put every file the way it was when you made "
                                          "the mark (same safety checks as `rewind`; reverse it with `redo`)")
    rt.add_argument("name", help="a mark name from `marks`")
    rt.add_argument("--only", action="append", metavar="PATH",
                    help="put back only this file (or the files under this directory); repeat for more")
    rt.add_argument("-n", "--dry-run", action="store_true", help="show what it would change, change nothing")
    rt.add_argument("--force", action="store_true",
                    help="jump back even over a file you changed by hand since (your bytes are kept as a step, "
                         "so it can be undone)")
    gd = sub.add_parser("guard", help="protect files the agent should never touch (.env, 'secrets/', '*.pem'): "
                                      "the hook warns you, and tells the agent, the moment one changes. No "
                                      "pattern: list them")
    gd.add_argument("patterns", nargs="*", metavar="PATTERN",
                    help="a path relative to the project root (an absolute path, or one with '..', is taken "
                         "from the current directory); end with / for a directory; * ? [ for a glob")
    gd.add_argument("--check", action="store_true",
                    help="list every guarded file the session's steps changed and that is still changed "
                         "(exit 1 if any)")
    gd.add_argument("--session", help="with --check; default: the newest session with a change still in place")
    ug = sub.add_parser("unguard", help="stop guarding a pattern")
    ug.add_argument("pattern", help="a pattern exactly as `guard` lists it")
    bl = sub.add_parser("blame", help="which agent step wrote each line of a file (FILE), or one line "
                                      "(FILE:LINE), with how to see that step and take it back")
    bl.add_argument("target", metavar="FILE[:LINE]", help="a file, or a file and a 1-based line number")
    bl.add_argument("--session", help="only this session's steps (default: every session, oldest first)")
    hi = sub.add_parser("history", help="one file's timeline: every step that created, changed or deleted it, "
                                        "oldest first, with how to put it back to any version")
    hi.add_argument("file", help="the file to trace")
    hi.add_argument("--session", help="only this session's steps (default: every session, oldest first)")
    ini = sub.add_parser("init", help="find the coding agents you use and add the hook to each (asks first)")
    ini.add_argument("--yes", "-y", action="store_true", help="install without asking")
    ini.add_argument("--global", dest="global_", action="store_true",
                     help="write each agent's user config (every project) instead of this project's")
    ini.add_argument("--agent", action="append", choices=sorted(agents.AGENTS), metavar="NAME",
                     help="set up only this agent (repeat for more), even when it is not detected: "
                          + ", ".join(sorted(agents.AGENTS)))
    ini.add_argument("--undo", action="store_true",
                     help="remove every rewindagents hook init added (other hooks and settings stay; files that "
                          "held only our hook are deleted); the recorded history is kept")
    st = sub.add_parser("status", help="say, per agent config file, whether the rewindagents hook is there and "
                                       "can still run, then how many records this project's log holds, when the "
                                       "last was written and whether it verifies (exit 1 when a hook is stale or "
                                       "the log does not verify)")
    st.add_argument("--global", dest="global_", action="store_true", help="check each agent's user config instead")
    br = sub.add_parser("branch", help="keep the current files as a branch, then rewind to step N")
    br.add_argument("step", type=int)
    br.add_argument("--name", required=True, help="branch name (git: rewindagents/<name>)")
    br.add_argument("--session", help="default: the session that wrote the last record")
    br.add_argument("--force", action="store_true",
                    help="branch even when a file changed after the steps it takes back (see rewind --force)")
    fk = sub.add_parser("fork", help="start a separate run from step N: a new directory (a git worktree in a repo) "
                                     "holding the files as they were right after step N, with its own log")
    fk.add_argument("step", type=int, help="step number from `replay` (0 = before the first step)")
    fk.add_argument("--name", required=True, help="the run's name (git branch rewindagents/run/<name>)")
    fk.add_argument("--session", help="default: the session that wrote the last record")
    fk.add_argument("--dir", help="where to make it (default: next to the project, <project>-<name>)")
    cp = sub.add_parser("compare", help="line up runs forked from the same step: steps, agents, files and lines "
                                        "changed, which runs ended the same, and your check command in each")
    cp.add_argument("runs", nargs="*", metavar="RUN",
                    help="run names or directories (default: this project and every run forked from it)")
    cp.add_argument("--check", metavar="CMD", help="run this command (your tests) in each run; its exit code "
                                                   "is the result")
    cp.add_argument("--check-timeout", type=float, default=600.0, metavar="SECONDS",
                    help="stop a check after this long (default: %(default)g)")
    cp.add_argument("--diff", action="store_true", help="with two runs: how they differ, as a unified diff")
    cp.add_argument("--json", action="store_true", help="print the comparison as JSON")
    ex = sub.add_parser("export", help="write a session as one self-contained HTML page (steps, inputs, results, file diffs)")
    ex.add_argument("--session", help="default: the session that wrote the last record")
    ex.add_argument("--out", help="file to write (default: .rewindagents/replay-<session>.html)")
    ex.add_argument("--no-contents", action="store_true",
                    help="leave inputs, results and diffs out: steps, tools and paths only")
    ex.add_argument("--no-redact", action="store_true",
                    help="keep secrets (API keys, tokens, private keys, .env values) as recorded")
    se = sub.add_parser("sessions", help="list every session in the log: id, first and last time, steps, files touched")
    se.add_argument("--grep", metavar="TEXT",
                    help="only sessions with a step whose command, file or input mentions TEXT (any case); "
                         "the matching steps are listed")
    se.add_argument("--no-redact", action="store_true",
                    help="print secrets in the --grep step lines as recorded; by default they are replaced, as "
                         "in replay")
    se.add_argument("--json", action="store_true",
                    help="print one JSON object instead (format rewindagents-sessions): each session's id, "
                         "step count and first/last time")
    bu = sub.add_parser("bundle", help="write one session and the file copies it names to one file, "
                                       "to replay and rewind it on another machine or clone")
    bu.add_argument("--session", help="default: the session that wrote the last record")
    bu.add_argument("--out", required=True, help="file to write")
    bu.add_argument("--no-redact", action="store_true",
                    help="carry secrets (API keys, tokens, private keys, .env values) as recorded")
    im = sub.add_parser("import", help="check a bundle, then add its session to this project's log; "
                                       "file paths move to this project")
    im.add_argument("file", help="a file written by `bundle`")
    g = sub.add_parser("gc", help="delete stored file copies that no log record and no pending scan names")
    g.add_argument("-n", "--dry-run", action="store_true", help="print what would be deleted, delete nothing")
    g.add_argument("--drop-pending-older-than", type=float, metavar="DAYS",
                   help="first remove pending scans older than DAYS (at least 1): a command whose after-scan "
                        "never ran (agent killed, crash); its step then rewinds as unscanned")
    ui_p = sub.add_parser("ui", help="open the timeline in your browser: every step, its diffs, rewind from any step "
                                     "(127.0.0.1 only, one-time link)")
    ui_p.add_argument("--session", help="session to show first (default: the latest)")
    ui_p.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: a free one)")
    ui_p.add_argument("--no-open", action="store_true", help="print the link, do not open a browser")

    a = ap.parse_args(argv)
    explicit_log = a.log is not None
    a.explicit_log = explicit_log
    if not explicit_log:
        a.log = str(project.default_log())
        if a.cmd in ("guard", "unguard") and not Path(a.log).exists():
            root = _first_store_root(Path.cwd())
            if root is not None:
                a.log = str(root / project.STORE / "log.jsonl")
                print(f"project: {root}")
    try:
        return _dispatch(a, explicit_log)
    except sessions.SessionError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1
    except OSError as e:   # a file we were asked to write or read: say which and why, not a traceback
        what = f"{e.strerror}: {e.filename}" if e.strerror and e.filename else str(e)
        print(f"rewindagents: {what}", file=sys.stderr)
        return 1


def _first_store_root(cwd: Path) -> Path | None:
    """With no log yet: the directory the hook will record into for an agent working anywhere in this project,
    when that is not `cwd`. A `.rewindagents/` written in a subdirectory (a guard.json, say) would make the hook
    stop its walk up there (project.find_store_root), splitting one project's steps across two logs, and the
    hook at the root would never read that guard. So: an existing store above, else the enclosing git
    repository's top level, else what the hook would use (project.root_for: CLAUDE_PROJECT_DIR). None: cwd."""
    real = lambda p: Path(os.path.realpath(p))                 # noqa: E731
    cwd = Path(os.path.abspath(cwd))
    root = project.find_store_root(cwd)
    if root is None:
        try:
            home = real(Path.home())
        except RuntimeError:
            home = None
        for d in (cwd, *cwd.parents):
            if home is not None and d != cwd and (real(d) == home or real(d) in home.parents):
                break                       # the same limit as the hook's walk: never climb into or above ~
            if (d / ".git").exists():
                root = d
                break
    if root is None:
        root = project.root_for(cwd)
    return None if real(root) == real(cwd) else root


def _dispatch(a: argparse.Namespace, explicit_log: bool) -> int:
    if getattr(a, "session", None) and a.cmd not in ("record", "hook") and Path(a.log).exists():
        a.session = sessions.resolve(a.log, a.session)     # exact id, or a unique prefix of one
    if a.cmd == "mcp":
        from . import mcp as mcp_server            # imported lazily: most invocations never need it
        return mcp_server.serve()
    if a.cmd == "hook":
        return hook.run(agent=a.agent)
    if a.cmd == "install":
        target = a.settings or agents.config_path(agents.AGENTS[a.agent])
        try:
            kind = hook.ephemeral()
        except RuntimeError:  # hook.ephemeral()'s own Path.home() call, unguarded (hook.py, a different
            kind = None       # squad's file): no HOME/USERPROFILE means that check just can't run here
        if kind:
            print(f"rewindagents: not installed: {hook.ephemeral_message(kind)}", file=sys.stderr)
            return 2
        existed = Path(target).exists()
        try:
            dead = hook.replace_stale(target, agent=a.agent)
            # Pass the already-computed command: hook.install() only calls the unguarded hook.ephemeral()
            # itself when `command` is omitted, and the `kind` check above already covers that for this run.
            changed = hook.install(target, command=hook.hook_command(a.agent), agent=a.agent)
        except ValueError as e:   # bad JSON or a wrong shape (agents._load); the file is not written
            print(f"rewindagents: not installed: {e}; fix the file or move it aside", file=sys.stderr)
            return 1
        print(f"{'installed in' if changed else 'already installed in'} {target}")
        for _, why in dead:
            print(f"  replaced a stale rewindagents hook: {why}")
        if changed and not existed:
            # As init does: a file we created names this machine's Python, so keep it out of the user's commits
            # (this clone's .git/info/exclude, never .gitignore), and record it so `init --undo` may delete it.
            cwd = Path.cwd().resolve()
            setup.remember_created(cwd, [Path(target)])
            if setup.keep_out_of_git(cwd, [Path(target)]):
                print(f"Kept out of git (.git/info/exclude, this clone only): {target}. It names this machine's "
                      f"Python; teammates run `{invocation()} init` themselves.")
        return 0
    if a.cmd == "status":
        here = Path(".rewindagents/log.jsonl")
        if not explicit_log and Path(a.log) != here:     # found in a parent directory: that is the project
            root = rewind.project_root(a.log)
            print(f"project: {root}")
            code = setup.status(global_=a.global_, root=root)
        else:
            code = setup.status(global_=a.global_, log_path=a.log)
        return max(code, _damaged_side_files(a.log))
    if a.cmd == "uninstall":
        target = a.settings or agents.config_path(agents.AGENTS[a.agent])
        try:
            changed = hook.uninstall(target, agent=a.agent)
        except ValueError as e:
            print(f"rewindagents: nothing removed: {e}; fix the file or move it aside", file=sys.stderr)
            return 1
        if changed:
            print(f"removed from {target}")
            return 0
        others = _other_hooks(a.agent, target)
        if others:
            # `uninstall` removes only the exact command this install writes; one from another Python (a deleted
            # venv, a clone) is still a rewindagents hook, and "not installed" would read as "nothing to do".
            print(f"rewindagents: {target} holds another rewindagents hook ({others[0]}), not the one this install "
                  f"writes; left unchanged. {_remove_any_hook(a.agent, target)}", file=sys.stderr)
            return 1
        print(f"not installed in {target}; left unchanged")
        return 0
    if a.cmd == "init":
        if a.undo:
            return setup.undo(global_=a.global_, only=a.agent)
        return setup.main(yes=a.yes, global_=a.global_, only=a.agent)
    if a.cmd == "compare":
        return _compare(a)
    # Commands that read the log. `marks`, `unmark` and `guard` (list / add / remove) work before the first
    # session; `guard --check` reads the log.
    if (a.cmd in ("verify", "show", "replay", "rewind", "revert", "branch", "export", "sessions", "bundle", "gc", "diff",
                  "fork", "summary", "undo", "redo", "mark", "rewind-to", "history", "blame", "ui")
            or (a.cmd == "guard" and a.check)) \
            and not Path(a.log).exists():
        print(f"rewindagents: no log at {a.log}" + ("" if explicit_log else ", here or in a parent directory"),
              file=sys.stderr)
        if not explicit_log:
            print(f"Nothing has been recorded for this project yet. Add the hook with `{invocation()} init`, run "
                  f"your agent, then try again; `{invocation()} status` checks the hook.", file=sys.stderr)
        return 2
    if a.cmd == "ui":
        from . import ui
        return ui.run(a.log, a.session, a.port, open_browser=not a.no_open)
    if a.cmd == "fork":
        try:
            d = runs.fork(a.log, a.step, a.name, a.session, a.dir)
        except rewind.StepRangeError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 2
        except (runs.RunError, rewind.RewindError) as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        where = f"git worktree on branch {d['git_branch']}" if d["git_branch"] else "a plain directory (not a git repo)"
        print(f"run {d['name']}: {d['dir']}")
        print(f"  {_count(d['files'], 'file')} as they were right after step {d['step']} of session {d['session']}; {where}")
        if d.get("drift"):
            print(f"  WARNING  {len(d['drift'])} file(s) changed after the steps this run starts before, so the run "
                  f"starts without those changes (your project keeps them):")
            for x in d["drift"]:
                print(f"    {x['path']}: {x['why']}")
        if d["hooked"]:
            print(f"  recorded there: {', '.join(d['hooked'])} (their hook is in the run's config or your global one)")
        else:
            print(f"  no agent hook reaches it, so an agent's steps there will not be recorded: run "
                  f"`{invocation()} init` in it (compare still compares the files)")
        print(f"  next: cd {d['dir']} and let any agent (or you) continue; then, back here: {invocation()} compare")
        return 0
    if a.cmd == "gc":
        days = a.drop_pending_older_than
        if days is not None and not days >= gc.MIN_DROP_DAYS:       # `not >=` also catches nan
            print(f"rewindagents: --drop-pending-older-than must be at least {gc.MIN_DROP_DAYS:g}: pending scans "
                  f"younger than {gc.MIN_DROP_DAYS:g} day are never dropped (got {days:g}); nothing deleted",
                  file=sys.stderr)
            return 2
        try:
            d = gc.gc(a.log, dry_run=a.dry_run, drop_older_than=a.drop_pending_older_than)
        except gc.GcError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        for line in gc.lines(d):
            print(line)
        return 1 if d["torn"] else 0
    if a.cmd in ("bundle", "import"):
        root = rewind.project_root(a.log)
        try:
            if a.cmd == "bundle":
                d = bundle.bundle(a.log, a.out, a.session, redact=not a.no_redact)
            else:
                d = bundle.import_bundle(a.file, a.log)
        except bundle.BundleError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        if a.cmd == "bundle":
            print(f"wrote {rewind.relative(d['out'], root)}: session {d['session']}, {_count(d['steps'], 'step')}, "
                  f"{_count(d['records'], 'record')}, {_count(d['objects'], 'stored file')}, {d['bytes']:,} bytes")
            print(_redaction_line(d["redacted"]))
        else:
            print(f"imported session {d['session']}: {_count(d['steps'], 'step')}, {_count(d['records'], 'record')}, "
                  f"{_count(d['objects'], 'stored file')} ({d['already_here']} already here)")
            print(f"  file paths moved from {d['from_root']} to {d['root']}")
            print(f"  replay it with: {invocation()} replay --session {d['session']}")
            if d["torn"]:
                print(f"  note: this log has a torn write ({d['torn']}); the torn line stays where it is and the "
                      f"imported records chain on from the last whole record")
                return 1
        return 0
    if a.cmd == "diff":
        if a.json:
            return _diff_json(a)
        return diffs.run(a.log, a.step, a.session, a.paths)
    if a.cmd == "summary":
        if a.json:
            return _summary_json(a)
        try:
            d = summaries.summarize(a.log, a.session)
        except rewind.RewindError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        for line in summaries.lines(d, invocation(), explicit_session=bool(a.session)):
            print(line)
        return 0
    if a.cmd == "replay":
        if a.n is not None:
            if a.step is not None and a.step != a.n:
                print(f"rewindagents: replay {a.n} and --step {a.step} name different steps; give one",
                      file=sys.stderr)
                return 2
            a.step = a.n
        if a.last is not None and a.step is not None:
            print("rewindagents: --last lists the last N steps; a step number (replay N / --step N) shows one; "
                  "give one of them", file=sys.stderr)
            return 2
        if a.json:
            return _replay_json(a)
        if a.diff and a.step is None:
            print("rewindagents: --diff needs a step: replay N --diff, or --step N --diff (diff N compares now with "
                  "step N)",
                  file=sys.stderr)
            return 2
        return _replay(a.log, a.session, a.step, a.diff, redact=not a.no_redact, last=a.last)
    if a.cmd == "sessions":
        found = sessions.sessions(a.log, a.grep)
        if a.json:
            print(json.dumps(jsonout.sessions_payload_from(found), ensure_ascii=False))
            return 1 if a.grep and not found else 0
        out, k = sessions.lines_redacted(found, root=rewind.project_root(a.log), redact=not a.no_redact)
        for line in out:
            print(line)
        diffs.redaction_note(k, sys.stderr)
        if a.grep and not found:
            print(f"rewindagents: no session mentions {a.grep!r}", file=sys.stderr)
            return 1
        return 0
    if a.cmd == "export":
        try:
            d = export.export(a.log, a.session, a.out, contents=not a.no_contents, redact=not a.no_redact)
        except export.ExportError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        print(f"wrote {rewind.relative(d['out'], rewind.project_root(a.log))}: session {d['session']}, "
              f"{_count(len(d['steps']), 'step')}, {d['bytes']:,} bytes")
        print(_redaction_line(d["redacted"] if d["redact"] else None))
        if not d["chain_ok"]:
            print(f"rewindagents: the log does not verify ({d['chain_msg']}); the page says so", file=sys.stderr)
            return 1
        return 0
    if a.cmd == "revert":
        return _revert(a)
    if a.cmd in ("undo", "redo"):
        return _undo_redo(a)
    if a.cmd in ("mark", "marks", "unmark", "rewind-to"):
        return _marks(a)
    if a.cmd == "history":
        return _history(a)
    if a.cmd == "blame":
        return _blame(a)
    if a.cmd in ("guard", "unguard"):
        return _guard(a)
    if a.cmd == "rewind" and a.json:
        return _rewind_json(a)
    if a.cmd in ("rewind", "branch"):
        try:
            if a.cmd == "rewind":
                p = rewind.rewind(a.log, a.step, a.session, dry_run=a.dry_run, only=a.only, force=a.force)
            else:
                p = rewind.branch(a.log, a.step, a.name, a.session, force=a.force)
        except rewind.DriftError as e:
            _refused(e.plan, a)
            return 1
        except rewind.StepRangeError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 2
        except rewind.RewindError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        _report(p, dry_run=getattr(a, "dry_run", False), root=rewind.project_root(a.log))
        # README: "If anything could not be restored, the exit code is 1" - an unscanned step counts, and so
        # does a background command whose after-scan may have been early (nobody can say it was all restored).
        if p.get("drift") and getattr(a, "dry_run", False) and not a.force:
            return 1        # the real rewind would refuse
        return 1 if p["cannot"] or p["bash_uncovered"] or p["scan_early"] or p.get("torn") else 0
    if a.cmd == "record":
        try:
            call = json.load(sys.stdin)
        except ValueError as e:
            print(f"rewindagents: stdin is not JSON: {e}", file=sys.stderr)
            return 2
        if not isinstance(call, dict) or "tool" not in call:
            print("rewindagents: stdin must be an object with a 'tool' key", file=sys.stderr)
            return 2
        rec = log.Recorder(a.log).record(a.session, call["tool"], call.get("args"), call.get("result"),
                                         actor=call.get("actor", "agent"))
        print(rec["hash"])
        return 0
    if a.cmd == "verify":
        if a.head is not None:
            h = a.head.strip().lower()
            if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
                # a short or mistyped hash can never match, and TAMPERED would blame the log for it
                print(f"rewindagents: --head needs the full 64-character hash printed by `{invocation()} head` "
                      f"(got {len(a.head.strip())} characters); nothing was checked", file=sys.stderr)
                return 2
            a.head = h
        ok, n, msg = log.verify(a.log, a.head)
        print(f"{'OK' if ok else 'TAMPERED'}: {n} records, {msg}")
        return 0 if ok else 1
    if a.cmd == "head":
        print(log.head(a.log))
        return 0
    from . import redact as _redact
    found = 0
    for rec in log.read(a.log, a.session):
        args = rec["args"]
        if not a.no_redact:                  # terminal output gets pasted into issues and chats, as for replay
            args, k = _redact.value(args)
            found += k
        print(f"{rec['seq']:>5}  {rec['session']}  {rec.get('event', '')}  {rec['tool']}  "
              f"{json.dumps(args, ensure_ascii=False)}")
    diffs.redaction_note(found, sys.stderr)
    return 0


def _undo_redo(a: argparse.Namespace) -> int:
    """`undo [N]` / `redo`: the panic-moment front door over rewind. No step numbers -- undo counts back
    over the agent's own change-steps from where the files are now; redo reverses the last undo."""
    only = getattr(a, "only", None)
    hits = rewind._matcher(only) if only else None

    def live_of(st: list[dict]) -> list[dict]:
        live = rewind.live_changes(st, reverts=True)
        if hits:
            # `undo --only FILE` means the agent's last change TO that file, not its last change overall
            live = [s for s in live if any(hits(c.get("path") or "") for c in s.get("checkpoints") or [])]
        return live

    if a.session:
        session = a.session
    else:
        # the newest session that has something to undo (or redo): a new agent chat that only read files
        # is the newest session, and must not hide the changes of the one before it
        wants = (lambda st: rewind.redo_target(st) is not None) if a.cmd == "redo" else live_of
        session, newest = rewind.newest_session_where(a.log, wants)
        if session is not None and session != newest:
            what = "has nothing to redo" if a.cmd == "redo" else "changed no files that are still changed"
            if only:
                what = f"has no change to {', '.join(only)} that is still in place"
            print(f"(session {session}; the newest session, {newest}, {what})")
    if session is None:
        print(f"rewindagents: nothing is recorded yet, so there is nothing to {a.cmd}", file=sys.stderr)
        return 1
    all_steps = rewind.steps(a.log, session)
    root = rewind.project_root(a.log)
    if a.cmd == "redo":
        target = rewind.redo_target(all_steps)
        if target is None:
            last = all_steps[-1] if all_steps else {}
            why = ("the last undo was already redone" if last.get("redo")
                   else "the last recorded step is not an undo to reverse")
            print(f"rewindagents: nothing to redo -- {why} (`{invocation()} replay` shows the timeline)",
                  file=sys.stderr)
            return 1
        human = "redo the last undo"
    else:
        live = live_of(all_steps)
        if not live:
            if getattr(a, "only", None):
                print(f"rewindagents: nothing to undo -- the agent has no change to {', '.join(a.only)} that is "
                      f"still in place", file=sys.stderr)
            else:
                print("rewindagents: nothing to undo -- the files are already back to before the agent's first "
                      "change", file=sys.stderr)
            return 1
        if a.steps < 1:
            print(f"rewindagents: N must be 1 or more (got {a.steps})", file=sys.stderr)
            return 2
        n = len(live) if a.all else min(a.steps, len(live))
        if not a.all and a.steps > len(live):
            print(f"note: the agent made {len(live)} change{'s' if len(live) != 1 else ''} in all; "
                  f"undoing every one", file=sys.stderr)
        target = 0 if n >= len(live) else live[-n]["step"] - 1     # same rule as rewind.undo_target
        undone = [s["reverted"] for s in live[-n:] if s.get("reverted") is not None]
        if n == 1 and undone:
            human = f"undo the revert of step {undone[0]}"
        elif undone:
            human = (f"undo the last {n} changes (including the revert of "
                     f"{', '.join(f'step {k}' for k in undone)})")
        else:
            human = ("undo the agent's last change" if n == 1
                     else f"undo the agent's last {n} changes")
        if getattr(a, "only", None):
            human += f" to {', '.join(a.only)}"
        else:
            # after an `undo --only`, files sit at different steps: put back only the files these steps
            # changed, or a rewind to one step would move the others too
            only = rewind.still_changed(all_steps, live[-n:])
    try:
        p = rewind.rewind(a.log, target, session, dry_run=a.dry_run,
                          only=only if a.cmd == "undo" else None, force=a.force, redo=a.cmd == "redo")
    except rewind.DriftError as e:
        _refused(e.plan, a)
        return 1
    except rewind.StepRangeError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 2
    except rewind.RewindError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1
    _undo_report(p, a.cmd, human, dry_run=a.dry_run, root=root, again=_again(a),
                 force=a.force)
    if p.get("drift") and a.dry_run and not a.force:
        return 1
    return 1 if p["cannot"] or p["bash_uncovered"] or p["scan_early"] or p.get("torn") else 0


def _again(a: argparse.Namespace) -> str:
    """The command the user typed for undo / redo / rewind-to, without --dry-run: what a preview tells them to
    run for real. Every argument that shapes the plan is kept (N, --all, each --only, --session, --force, the
    mark name), shell-quoted, so the printed command does exactly what the preview showed."""
    words = []
    if getattr(a, "explicit_log", False):
        words += ["--log", a.log]
    words.append(a.cmd)
    if a.cmd == "rewind-to":
        words.append(a.name)
    if a.cmd == "undo":
        if a.all:
            words.append("--all")
        elif a.steps != 1:
            words.append(str(a.steps))
    for q in getattr(a, "only", None) or []:
        words += ["--only", q]
    if getattr(a, "session", None):
        words += ["--session", a.session]
    if a.force:
        words.append("--force")
    return " ".join([invocation()] + [shlex.quote(w) for w in words])


def _undo_report(p: dict, cmd: str, human: str, dry_run: bool, root, again: str, force: bool) -> None:
    n = len(p["restore"]) + len(p["delete"])
    verb = "would put back" if dry_run else "put back"
    if n == 0 and not p["cannot"]:
        print(f"{human}: nothing to {'put back' if cmd != 'redo' else 'restore'} -- the files already match "
              f"that point (session {p['session']})")
        return
    if p.get("only"):           # only these files move: the others stay where they are
        names = [rewind.relative(q, root) for q, _ in p["restore"]] + [rewind.relative(q, root) for q in p["delete"]]
        where = f"{', '.join(names)} now as after step {p['to_step']}"
    else:
        where = f"now at step {p['to_step']} of {p['steps']}"
    print(f"{human} -- {verb} {n} file{'s' if n != 1 else ''} (session {p['session']}, {where}):")
    for path, _ in p["restore"]:
        print(f"  put back  {rewind.relative(path, root)}")
    for path in p["delete"]:
        print(f"  remove    {rewind.relative(path, root)}   (the agent had created it)")
    for path, why in p["cannot"]:
        print(f"  CANNOT    {rewind.relative(path, root)}: {why}")
    for q in p.get("unmatched") or []:
        print(f"  skip      {q}: the agent did not change it")
    if p.get("drift") and dry_run:
        # the same warning `rewind --dry-run` gives: without it the preview exits 1 with no reason, and the
        # real command then refuses
        d = len(p["drift"])
        print(f"  WARNING   {d} file{'s' if d != 1 else ''} changed after the steps this takes back; doing it "
              f"would overwrite {'those changes' if d != 1 else 'that change'}:")
        for line in drift_lines(p, root, "    "):
            print(line)
        if not force:
            print(f"  a real {cmd} refuses this unless you add --force (your current bytes are then kept as a "
                  f"step, so `{invocation()} redo` gets them back)")
    if dry_run:
        print(f"  this is a preview; run `{again}` without --dry-run (or -n) to do it")
    elif p.get("record") and cmd != "redo":
        print(f"  changed your mind? reverse this with:  {invocation()} redo")
    if p["bash_uncovered"]:
        print(f"  note: {p['bash_uncovered']} step(s) could not be fully put back (a command or edit whose "
              f"before/after scan did not finish)")
    if p["scan_early"]:
        print(f"  note: {p['scan_early']} background command(s) may not be fully put back (their after-scan "
              f"may have run before they finished)")
    if p.get("torn"):
        print(f"  note: the log has a torn write ({p['torn']}); some changes may not have been put back")


def _damaged_side_files(log_path: str) -> int:
    """`status`: warn about a marks.json or guard.json that cannot be read. The hook treats a damaged guard file as
    no guards (it never fails a tool call), so without this line guarding stops with no word. 1 if any."""
    from . import guard, marks
    found = [w for w in (guard.damaged(rewind.project_root(log_path)), marks.damaged(log_path)) if w]
    for why in found:
        print(f"WARNING {why}; fix it or move it aside (while guard.json is damaged the hook guards nothing)")
    return 1 if found else 0


def _guard(a: argparse.Namespace) -> int:
    from . import guard
    root = rewind.project_root(a.log)
    why = guard.damaged(root)
    if why:   # refuse every guard command: a write would replace the patterns still in the file, and a listing
        #       or --check saying "nothing guarded" would hide that the hook now checks none of them
        print(f"rewindagents: {why}; nothing was changed, and until it is fixed the hook guards nothing. Fix "
              f"the file, or move it aside and run `{invocation()} guard PATTERN...` again", file=sys.stderr)
        return 1
    try:
        if a.cmd == "unguard":
            gone = guard.remove(root, a.pattern)
            if gone is None:
                have = ", ".join(guard.load(root)) or "none"
                print(f"rewindagents: '{a.pattern}' is not guarded (guarded: {have})", file=sys.stderr)
                return 1
            print(f"no longer guarding {gone}")
            return 0
        have = guard.add(root, a.patterns) if a.patterns else None
    except guard.PatternError as e:
        print(f"rewindagents: {e}; nothing changed", file=sys.stderr)
        return 2
    if a.patterns:
        print(f"guarding {len(have)} pattern{'s' if len(have) != 1 else ''}: {', '.join(have)}")
        print("  the hook now warns you (and tells the agent) the moment a call changes one; "
              f"`{invocation()} guard --check` lists any already changed")
        return 0
    patterns = guard.load(root)
    if not a.check:
        if not patterns:
            print(f"nothing guarded yet -- e.g. `{invocation()} guard .env 'secrets/' '*.pem'`")
        for p in patterns:
            print(f"  {p}")
        return 0
    if not patterns:
        print("nothing guarded, so nothing to check")
        return 0
    session, newest = (a.session, a.session) if a.session else \
        rewind.newest_session_where(a.log, lambda st: bool(rewind.live_changes(st)))
    if session is None:
        print("nothing recorded yet")
        return 0
    if session != newest:
        print(f"(session {session}; the newest session, {newest}, changed no files that are still changed)")
    all_steps = rewind.steps(a.log, session)
    seen: dict[str, int] = {}
    for s in rewind.live_changes(all_steps):
        paths = [c.get("path") for c in s.get("checkpoints") or [] if isinstance(c, dict)]
        for r, _ in guard.hits(root, [p for p in paths if p], patterns):
            seen[r] = s["step"]                      # the latest live step that changed it
    if not seen:
        print(f"no guarded file was changed in session {session}")
        return 0
    print(f"{len(seen)} guarded file{'s' if len(seen) != 1 else ''} changed in session {session}:")
    for r, step in seen.items():
        print(f"  {r}  (last changed at step {step}) -- put it back: {invocation()} undo --only {r}")
    return 1


def _blame(a: argparse.Namespace) -> int:
    from . import blame as bl
    path, line = a.target, None
    head, sep, tail = a.target.rpartition(":")
    if sep and tail.isdigit() and head and not Path(a.target).exists():
        path, line = head, int(tail)
    root = rewind.project_root(a.log)
    try:
        b = bl.blame(a.log, path, a.session)
    except bl.NoVersions:
        rel = rewind.relative(Path(path).resolve(), root)
        where = f"in session {a.session}" if a.session else "in any recorded session"
        print(f"rewindagents: no recorded step {where} changed {rel}", file=sys.stderr)
        for line in _elsewhere(a.log, path, rel, a.session, "blame"):
            print(line, file=sys.stderr)
        return 1
    except rewind.RewindError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1
    rel = rewind.relative(b["target"], root)
    rows = b["lines"]
    many = len({s["session"] for s in b["steps"].values()}) > 1     # lines from more than one session
    latest = rewind.latest_session(a.log)

    def label(n) -> str:
        s = b["steps"][n]
        return f"{s['session'][:8]} step {s['step']}" if many else f"step {s['step']}"

    def who(n: int) -> str:
        return "before" if n == bl.BEFORE else "by hand" if n == bl.HAND else label(n)

    def about(n: int) -> str:
        if n == bl.BEFORE:
            return ("already in the file before the agent first changed it" if many
                    else "already in the file before the session first changed it")
        if n == bl.HAND:
            return (f"not from a recorded step: changed after {label(b['last_step'])} (by hand, or by a tool the "
                    f"hook does not see)")
        s = b["steps"][n]
        return f"{s['tool']}: {rewind.summary(s, root=root)}"

    def in_session(n: int) -> str:        # replay and revert default to the newest session
        sid = b["steps"][n]["session"]
        return "" if sid == latest else f" --session {sid}"

    if b["absent"]:
        print(f"{rel} does not exist now (last recorded change: {label(b['last_step'])}); "
              f"`{invocation()} history {rel}` lists its steps")
        return 1
    if line is not None:
        if not 1 <= line <= len(rows):
            print(f"rewindagents: {rel} has {len(rows)} line{'s' if len(rows) != 1 else ''}; line {line} "
                  f"is out of range", file=sys.stderr)
            return 2
        n, text = rows[line - 1]
        print(f"{rel}:{line}  {text.rstrip()}")
        print(f"  written by {who(n)} -- {about(n)}")
        if n > 0:
            k = b["steps"][n]["step"]
            print(f"  see that step:            {invocation()} replay --step {k} --diff{in_session(n)}")
            print(f"  take back that step only: {invocation()} revert {k}{in_session(n)}")
        return 0
    width = max((len(who(n)) for n, _ in rows), default=6)
    for i, (n, text) in enumerate(rows, 1):
        print(f"{who(n):>{width}} {i:>5} | {text.rstrip()}")
    used = sorted({n for n, _ in rows}, key=lambda n: (n <= 0, n))
    print()
    for n in used:
        count = sum(1 for m, _ in rows if m == n)
        print(f"  {who(n):>{width}}: {count:>4} line{'s' if count != 1 else ' '}  {about(n)}")
    print(f"  one line in detail: {invocation()} blame {rel}:LINE")
    return 0


def _elsewhere(log_path, path, rel: str, session: str | None, cmd: str) -> list[str]:
    """Where to look next when `history` / `blame` found no step for `path` (in `session`, or in any session when
    it is None): the files under it (a directory has no timeline of its own), and, when one session was asked
    for, the log's other sessions (each agent chat is one)."""
    from . import history as hist
    out: list[str] = []
    root = rewind.project_root(log_path)
    under = hist.paths_under(log_path, path, session) if Path(path).is_dir() else []
    if under:
        out.append(f"  {rel} is a directory; files under it the agent changed"
                   f"{f' in session {session}' if session else ''}:")
        out += [f"    {rewind.relative(p, root)}" for p in under]
        out.append(f"  then: {invocation()} {cmd} FILE")
    others = len({r["session"] for r in log.read(log_path)} - {session}) if session else 0
    if others:
        out.append(f"  the log has {others} other session{'s' if others != 1 else ''}: "
                   f"`{invocation()} sessions --grep {shlex.quote(rel)}` lists the ones that mention it, then add "
                   f"--session ID")
    return out


def _history(a: argparse.Namespace) -> int:
    from . import history as hist
    rows, target = hist.file_history(a.log, a.file, a.session)
    root = rewind.project_root(a.log)
    rel = rewind.relative(target, root)
    if not rows:
        where = f"in session {a.session}" if a.session else "in any recorded session"
        print(f"the agent never created, changed or deleted {rel} {where}")
        for line in _elsewhere(a.log, a.file, rel, a.session, "history"):
            print(line)
        return 1
    sids = list(dict.fromkeys(r["session"] for r in rows))
    where = f"in session {sids[0]}" if len(sids) == 1 else f"across {len(sids)} sessions"
    print(f"{rel}: {len(rows)} change{'s' if len(rows) != 1 else ''} {where} (oldest first)")
    for r in rows:
        who = f"step {r['step']:>3}" if len(sids) == 1 else f"{r['session'][:8]} step {r['step']:>3}"
        print(f"  {who}  {r['change']:<28}  {r['tool']:<8} {r['summary']}")
    # rewind works within one session; it defaults to the newest, so name the session when that is not it
    latest = rewind.latest_session(a.log)
    last, first = sids[-1], sids[0]
    tail = "" if len(sids) == 1 and last == latest else " --session SESSION" if len(sids) > 1 else f" --session {last}"
    first_tail = "" if first == latest else f" --session {first}"
    print(f"  put it back to how it was right after any step:  {invocation()} rewind N --only {rel}{tail}")
    print(f"  or to before the agent ever touched it:          {invocation()} rewind 0 --only {rel}{first_tail}")
    return 0


def _marks(a: argparse.Namespace) -> int:
    """`mark` / `marks` / `unmark` / `rewind-to`: bookmarks in time over the same rewind machinery."""
    from . import marks
    why = marks.damaged(a.log)
    if why:            # refuse every mark command: a write would replace marks that are still in the file
        print(f"rewindagents: {why}; nothing was changed. Fix the file, or move it aside to start with no marks, "
              f"then run this again", file=sys.stderr)
        return 1
    if a.cmd == "mark":
        try:
            m = marks.set_mark(a.log, a.name, getattr(a, "session", None), force=a.force)
        except marks.ExistsError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1
        except marks.MarkError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 2
        old = m.get("moved_from")
        if old:
            print(f"moved mark '{a.name}' from step {old['step']} of session {old['session']} to step "
                  f"{m['step']} of session {m['session']} -- "
                  f"come back here any time with: {invocation()} rewind-to {a.name}")
        else:
            print(f"marked '{a.name}' at step {m['step']} of session {m['session']} -- "
                  f"come back here any time with: {invocation()} rewind-to {a.name}")
        return 0
    if a.cmd == "unmark":
        try:
            marks.remove(a.log, a.name)
        except marks.MarkError as e:
            print(f"rewindagents: {e}", file=sys.stderr)
            return 1 if isinstance(e, marks.UnknownMark) else 2
        print(f"removed mark '{a.name}'")
        return 0
    if a.cmd == "marks":
        rows = marks.listing(a.log)
        if not rows:
            print(f"no marks yet -- make one with `{invocation()} mark NAME` (before a risky agent task)")
            return 0
        import datetime
        for m in rows:
            when = datetime.datetime.fromtimestamp(m["created"]).strftime("%Y-%m-%d %H:%M")
            tail = "" if m["live"] else "  (that step is no longer in the session)"
            print(f"  {m['name']:<20} {when}  step {m['step']} of {m['session_steps']}  "
                  f"session {m['session']}{tail}")
        return 0
    # rewind-to
    try:
        m = marks.get(a.log, a.name)
    except marks.MarkError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1 if isinstance(e, marks.UnknownMark) else 2
    root = rewind.project_root(a.log)
    try:
        p = rewind.rewind_since(a.log, marks.seq_of(a.log, m), m["session"], m["step"], dry_run=a.dry_run,
                                only=a.only, force=a.force)
    except rewind.DriftError as e:
        _refused(e.plan, a)
        return 1
    except rewind.StepRangeError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 2
    except rewind.RewindError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1
    _undo_report(p, "rewind-to", f"rewind to mark '{a.name}'", dry_run=a.dry_run, root=root, again=_again(a),
                 force=a.force)
    others = [s for s in p["sessions"] if s != m["session"]]
    if others and (p["restore"] or p["delete"]):
        print(f"  covers every step recorded after the mark, including session{'s' if len(others) != 1 else ''} "
              f"{', '.join(others)}")
    if p.get("drift") and a.dry_run and not a.force:
        return 1
    return 1 if p["cannot"] or p["bash_uncovered"] or p["scan_early"] or p.get("torn") else 0


def _revert(a: argparse.Namespace) -> int:
    root = rewind.project_root(a.log)
    try:
        p = reverts.revert(a.log, a.step, a.session, dry_run=a.dry_run)
    except reverts.ConflictError as e:
        _revert_conflict(e.plan, root)
        return 1
    except rewind.StepRangeError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 2
    except rewind.RewindError as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1
    k, sid = p["step"], p["session"]
    if p["conflict"]:              # --dry-run: the same message a real revert gives, on stdout
        _revert_conflict(p, root, sys.stdout, dry_run=True)
        return 1
    verb = "would" if a.dry_run else "did"
    n = len(p["write"]) + len(p["delete"])
    print(f"session {sid}: revert step {k} of {p['steps']}, keeping the steps after it ({verb} change "
          f"{n} file{'s' if n != 1 else ''})")
    for q, _, _ in p["write"]:
        if q in p["merged"]:
            print(f"  merge    {rewind.relative(q, root)}: step {k}'s change taken out, later changes kept")
        else:
            print(f"  restore  {rewind.relative(q, root)}")
    for q in p["delete"]:
        print(f"  delete   {rewind.relative(q, root)}")
    for q in p["same"]:
        print(f"  same     {rewind.relative(q, root)}: already without step {k}'s change")
    for q, why in p["cannot"]:
        print(f"  CANNOT   {rewind.relative(q, root)}: {why}")
    if p.get("record"):
        print(f"  this revert is step {p['steps'] + 1}; undo it with: {invocation()} rewind {p['steps']} "
              f"--session {sid}")
    if p.get("early"):
        print(f"  note: step {k} ran a command in the background, so its after-scan may have run before it "
              f"finished; files it changed later were not seen")
    if p.get("torn"):
        print(f"  note: the log has a torn write ({p['torn']}); the call it was recording is not in the log")
    return 1 if p["cannot"] or p.get("early") or p.get("torn") else 0


def _revert_conflict(p: dict, root, out=None, dry_run: bool = False) -> None:
    out = out or sys.stderr
    k, sid = p["step"], p["session"]
    n = len(p["conflict"])
    head = "would conflict" if dry_run else "refused, nothing changed"
    print(f"rewindagents: revert {k} {head}: {n} file{'s' if n != 1 else ''} changed after step {k} where "
          f"step {k} changed {'them' if n != 1 else 'it'}:", file=out)
    for q, why in p["conflict"]:
        print(f"  CONFLICT {rewind.relative(q, root)}: {why}", file=out)
    print(f"  what step {k} changed: {invocation()} replay --step {k} --diff --session {sid}", file=out)
    only = " ".join(f"--only {rewind.relative(q, root)}" for q, _ in p["conflict"])
    print(f"  then either edit those lines back by hand, or put {'those files' if n != 1 else 'the file'} back as "
          f"{'they were' if n != 1 else 'it was'} before step {k}, losing the later changes in "
          f"{'them' if n != 1 else 'it'} (kept as a step, so it can be undone): "
          f"{invocation()} rewind {k - 1} {only} --force --session {sid}", file=out)


def _summary_json(a: argparse.Namespace) -> int:
    try:
        payload = jsonout.summary_payload(a.log, a.session)
    except rewind.RewindError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _diff_json(a: argparse.Namespace) -> int:
    """`diff --json`: the same plan `diff` (without --json) reads, as one JSON object on stdout instead of a
    diff on stdout and warnings on stderr; the warnings still go to stderr (CANNOT, drift, an unfinished
    scan), and the exit code is the same diff.run already returns for this plan."""
    try:
        payload, p = jsonout.diff_payload(a.log, a.step, a.session, a.paths)
    except rewind.StepRangeError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 2
    except rewind.RewindError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    root = rewind.project_root(a.log)
    for path_s, why in p["cannot"]:
        print(f"rewindagents: CANNOT {rewind.relative(path_s, root)}: {why}", file=sys.stderr)
    for q in p["unmatched"]:
        print(f"rewindagents: {q}: no step after step {a.step} changed it", file=sys.stderr)
    for d in p.get("drift") or []:
        print(f"rewindagents: WARNING {rewind.relative(d['path'], root)}: {rewind.drift_why(d)}; rewind {a.step} "
              f"would overwrite that, so it refuses without --force", file=sys.stderr)
    if p["bash_uncovered"]:
        print(f"rewindagents: note: {p['bash_uncovered']} step(s) after step {a.step} were not scanned before "
              f"and after; files they changed are not in this diff", file=sys.stderr)
    if p["scan_early"]:
        print(f"rewindagents: note: {p['scan_early']} step(s) after step {a.step} ran a command in the "
              f"background, so their after-scan may have run before it finished; files it changed later may "
              f"not be in this diff", file=sys.stderr)
    if p.get("torn"):
        print(f"rewindagents: note: the log has a torn write ({p['torn']}); the call it was recording is not "
              f"in the log, so files it changed may not be in this diff", file=sys.stderr)
    return jsonout.diff_exit_code(p)


def _replay_json(a: argparse.Namespace) -> int:
    if a.diff:
        print("rewindagents: --diff and --json are not supported together; `diff --json` shows a step's changes "
              "as JSON", file=sys.stderr)
        return 2
    try:
        payload = jsonout.replay_payload(a.log, a.session, step=a.step, redact_secrets=not a.no_redact, last=a.last)
    except rewind.StepRangeError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 2
    except rewind.RewindError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _rewind_json(a: argparse.Namespace) -> int:
    if not a.dry_run:
        print("rewindagents: --json needs --dry-run (a real rewind is not printed as JSON on the CLI; the MCP "
              "tool rewind_to_step does that, and it needs confirm:true)", file=sys.stderr)
        return 2
    try:
        p = rewind.rewind(a.log, a.step, a.session, dry_run=True, only=a.only, force=a.force)
    except rewind.StepRangeError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 2
    except rewind.RewindError as e:
        print(json.dumps(jsonout.error_payload(str(e)), ensure_ascii=False))
        return 1
    root = rewind.project_root(a.log)
    print(json.dumps(jsonout.rewind_plan_payload(p, root), ensure_ascii=False))
    return jsonout.rewind_dry_run_exit_code(p, a.force)


def _compare(a: argparse.Namespace) -> int:
    try:
        if a.diff:
            if len(a.runs) != 2:
                print("rewindagents: --diff needs exactly two runs: compare --diff RUN_A RUN_B", file=sys.stderr)
                return 2
            for text in runs.diff_runs(Path.cwd(), a.runs[0], a.runs[1]):
                sys.stdout.write(text)
            return 0
        c = runs.compare(Path.cwd(), a.runs or None, a.check, a.check_timeout)
    except (runs.RunError, rewind.RewindError) as e:
        print(f"rewindagents: {e}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(c, indent=1, sort_keys=True))
    else:
        for line in runs.lines(c):
            print(line)
    return 0


def _redaction_line(n: int | None) -> str:
    if n is None:
        return "  secrets kept as recorded (--no-redact)"
    return f"  {n} secret value{'s' if n != 1 else ''} replaced with [redacted ...]; --no-redact keeps them"


def _positive(value: str) -> int:
    """argparse type: a whole number of 1 or more (else a usage error, exit 2)."""
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {value!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more (got {n})")
    return n


def _replay(log_path: str, session: str | None, step: int | None, show_diff: bool = False,
            redact: bool = True, last: int | None = None) -> int:
    """With redact (the default, as for export and bundle), secrets in summaries, inputs, results and diffs are
    replaced before they reach the terminal: terminal output gets pasted into issues and chats."""
    from . import redact as _redact
    all_steps = rewind.steps(log_path, session)
    root = rewind.project_root(log_path)
    if step is None:
        found = 0
        shown = all_steps if last is None else all_steps[-last:]
        if len(shown) < len(all_steps):
            print(f"  ... {len(all_steps) - len(shown)} earlier step{'s' if len(all_steps) - len(shown) != 1 else ''} "
                  f"not shown (without --last, replay lists them all)")
        for s in shown:
            mark = f"  [{len(s['checkpoints'])} checkpointed]" if s["checkpoints"] else ""
            if (s.get("bash_scan") or {}).get("early"):
                mark += "  [background: scan may be early]"
            skipped = (s.get("bash_scan") or {}).get("skipped")
            if skipped and not s["checkpoints"]:
                mark += f"  [NOT checkpointed: {skipped}]"
            line = rewind.summary(s, width=sys.maxsize, root=root)
            if redact:
                line, k = _redact.text(line)
                found += k
            line = line if len(line) <= 80 else line[:77] + "..."   # redacted before the cut: no half token
            print(f"{s['step']:>5}  {s['tool']:<12}  {line}{mark}")
        diffs.redaction_note(found, sys.stderr)
        return 0
    if not 1 <= step <= len(all_steps):
        print(f"rewindagents: {rewind.range_message(step, session or rewind.latest_session(log_path), len(all_steps), 1)}",
              file=sys.stderr)
        return 2
    if show_diff:
        return diffs.step_run(log_path, all_steps, step, root, redact=redact)
    value = all_steps[step - 1]
    if not redact:
        print(export.show(value))
        return 0
    found = export.clips(value)                  # clip lengths as recorded, before redaction changes a head
    value, k = _redact.value(value)
    print(export.show(value, found))
    diffs.redaction_note(k, sys.stderr)
    return 0


def drift_lines(p: dict, root, indent: str = "  ") -> list[str]:
    """The files a rewind to p["to_step"] would overwrite although they changed after the steps it takes back."""
    out = []
    for d in p.get("drift") or []:
        out.append(f"{indent}{rewind.relative(d['path'], root)}: {rewind.drift_why(d)}")
    return out


def _refused(p: dict, a: argparse.Namespace) -> None:
    root = rewind.project_root(a.log)
    cmd = a.cmd if a.cmd in ("rewind", "branch", "undo", "redo") else "rewind"
    n = len(p["drift"])
    print(f"rewindagents: {cmd} refused, nothing changed: {n} file{'s' if n != 1 else ''} changed after the steps "
          f"it takes back, and it would overwrite {'those changes' if n != 1 else 'that change'}:", file=sys.stderr)
    for line in drift_lines(p, root):
        print(line, file=sys.stderr)
    print(f"  see exactly what would be lost: {invocation()} diff {p['to_step']} --session {p['session']}", file=sys.stderr)
    if cmd in ("undo", "redo"):
        print(f"  {cmd} anyway with --force: your current bytes are kept as a step, so you can get them back "
              f"with `{invocation()} redo`", file=sys.stderr)
    else:
        print(f"  {cmd} anyway with --force: the current bytes are kept as a step, so it can be undone with "
              f"`{invocation()} rewind {p['steps']} --session {p['session']}`", file=sys.stderr)


def _count(n: int, word: str) -> str:
    """'1 step', '2 steps': the count and the noun agree, as in the rest of the CLI's output."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def _report(p: dict, dry_run: bool, root) -> None:
    verb = "would" if dry_run else "did"
    print(f"session {p['session']}: rewind to step {p['to_step']} of {p['steps']} ({verb} change "
          f"{_count(len(p['restore']) + len(p['delete']), 'file')})")
    for path, _ in p["restore"]:
        print(f"  restore  {rewind.relative(path, root)}")
    for path in p["delete"]:
        print(f"  delete   {rewind.relative(path, root)}")
    for path, why in p["cannot"]:
        print(f"  CANNOT   {rewind.relative(path, root)}: {why}")
    for q in p.get("unmatched") or []:
        print(f"  skip     {q}: no step after step {p['to_step']} changed it")
    if p.get("drift"):
        n = len(p["drift"])
        if dry_run:
            print(f"  WARNING  {n} file{'s' if n != 1 else ''} changed after the steps this rewind takes back; "
                  f"rewinding would overwrite {'those changes' if n != 1 else 'that change'}:")
        else:
            print(f"  overwrote {n} file{'s' if n != 1 else ''} that changed after the steps it took back "
                  f"(--force); their bytes before this rewind are kept in it:")
        for line in drift_lines(p, root, "    "):
            print(line)
        if dry_run:
            print("  a real rewind refuses this unless you add --force (it then keeps the current bytes as a step, "
                  "so it can be undone)")
    if p.get("branch"):
        b = p["branch"]
        where = f"git branch {b['git_ref']} ({b['commit'][:12]})" if b["git_ref"] else "the rewindagents log only (not a git repo)"
        print(f"  previous files kept in {where}")
    if p.get("record"):
        print(f"  this {('branch' if p.get('branch') else 'rewind')} is step {p['steps'] + 1}; "
              f"undo it with: {invocation()} rewind {p['steps']} --session {p['session']}")
    if p["bash_uncovered"]:
        print(f"  note: {p['bash_uncovered']} step(s) after step {p['to_step']} were not scanned before and after "
              f"(a command or edit whose scan did not finish); files they changed were not put back")
    if p["scan_early"]:
        print(f"  note: {p['scan_early']} step(s) after step {p['to_step']} ran a command in the background, so "
              f"their after-scan may have run before it finished; files it changed later may not have been put back")
    if p.get("torn"):
        print(f"  note: the log has a torn write ({p['torn']}); the call it was recording is not in the log, "
              f"so files it changed may not have been put back")


if __name__ == "__main__":
    sys.exit(main())
