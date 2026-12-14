"""Guarded files: the ones you never want an agent to touch (.env, secrets/, *.pem, a lockfile).

`rewindagents guard .env 'secrets/' '*.pem'` writes the patterns to .rewindagents/guard.json. After each tool
call, the hook checks the files that call changed against them. On a hit it does NOT block the call (the hook
never blocks): Claude Code gets a warning shown to you (`systemMessage`) and a note to the agent
(`additionalContext`); every other agent gets the warning on stderr, because their stdout reply is fixed by
their docs. `guard --check` lists every guarded file the session's still-live steps changed.

A pattern is a path relative to the project root. One ending in '/' covers a directory; one with * ? [ is a
glob, matched against the relative path and against the file name; anything else is an exact file, or a
directory when it names one."""
from __future__ import annotations

import json
import os
from fnmatch import fnmatch
from pathlib import Path


def _file(root: Path) -> Path:
    return Path(root) / ".rewindagents" / "guard.json"


class DamagedError(ValueError):
    """guard.json exists but cannot be read as a list of patterns: refuse to write over it."""


def damaged(root: Path) -> str | None:
    """Why guard.json exists but cannot be used (bad JSON, not a list, unreadable), or None when it is fine or
    absent. While it is damaged the hook guards nothing, so the CLI says so instead of 'nothing guarded'."""
    f = _file(root)
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text())
    except (ValueError, OSError) as e:
        return f"{f}: cannot be read ({e})"
    if not isinstance(data, list):
        return f"{f}: is not a guard file (expected a list of patterns)"
    return None


def load(root: Path, strict: bool = False) -> list[str]:
    """The guard patterns. A damaged file reads as none (the hook never fails on it), unless `strict`: then
    DamagedError, so that `guard`/`unguard` do not write a fresh file over the patterns still in it."""
    why = damaged(root)
    if why:
        if strict:
            raise DamagedError(f"{why}; nothing was changed, and until it is fixed the hook guards nothing. "
                               f"Fix the file, or move it aside to start again, then run this again")
        return []
    f = _file(root)
    if not f.is_file():
        return []
    return [p for p in json.loads(f.read_text()) if isinstance(p, str)]


def ensure_store(store: Path) -> None:
    """Create .rewindagents/ with the `*` .gitignore the hook writes, so a guard or mark made before the first
    recorded step does not leave the store showing in `git status` (and committable)."""
    store.mkdir(parents=True, exist_ok=True)
    ignore = store / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")


def _save(root: Path, patterns: list[str]) -> None:
    f = _file(root)
    ensure_store(f.parent)
    tmp = f.with_name(f".{f.name}.tmp")
    tmp.write_text(json.dumps(patterns, indent=2))
    os.replace(tmp, f)


class PatternError(ValueError):
    """A pattern that could never match: empty, or a path outside the project."""


def normalize(pattern: str) -> str:
    p = pattern.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def resolve(root: Path, pattern: str, cwd: Path | None = None) -> str:
    """`pattern` as it is stored: relative to the project root. An absolute path, or one with '..', is taken
    from `cwd` (default: the current directory) and made root-relative (a trailing '/' kept), because the hook
    compares root-relative paths and would never match it as typed. A glob is kept as typed. PatternError for
    an empty pattern or a path outside the project."""
    p = normalize(pattern)
    if not p:
        raise PatternError(f"'{pattern}' is empty: give a path relative to the project root, e.g. .env")
    if any(c in p for c in "*?[") or not (os.path.isabs(pattern.strip()) or ".." in p.split("/")):
        return p
    full = os.path.normpath(os.path.join(cwd or os.getcwd(), pattern.strip()))
    r = rel(root, full)
    if r is None or r == ".":
        raise PatternError(f"'{pattern}' is {'the project root itself' if r == '.' else 'outside the project'} "
                           f"({root}): guard a file or directory inside it")
    return r + ("/" if p.endswith("/") else "")


def add(root: Path, patterns: list[str], cwd: Path | None = None) -> list[str]:
    have = load(root, strict=True)
    new = [resolve(root, p, cwd) for p in patterns]            # all or nothing: a bad one writes none
    for p in new:
        if p not in have:
            have.append(p)
    _save(root, have)
    return have


def remove(root: Path, pattern: str, cwd: Path | None = None) -> str | None:
    """Stop guarding `pattern`; the stored pattern removed, or None when it was not guarded."""
    have = load(root, strict=True)
    p = resolve(root, pattern, cwd)
    if p not in have and normalize(pattern) in have:
        p = normalize(pattern)                # stored as typed by an older version
    if p not in have:
        return None
    have.remove(p)
    _save(root, have)
    return p


def rel(root: Path, path_s: str) -> str | None:
    """`path_s` relative to the project root (posix), or None when it is outside it."""
    try:
        r = os.path.relpath(os.path.realpath(path_s), os.path.realpath(root))
    except ValueError:              # another drive on Windows
        return None
    if r == ".." or r.startswith(".." + os.sep):
        return None
    return r.replace(os.sep, "/")


def match(relpath: str, patterns: list[str], root: Path | None = None) -> str | None:
    """The first pattern that covers `relpath`, or None."""
    name = relpath.rsplit("/", 1)[-1]
    for p in patterns:
        if p.endswith("/"):
            if relpath.startswith(p):
                return p
        elif any(c in p for c in "*?["):
            if fnmatch(relpath, p) or fnmatch(name, p):
                return p
        elif relpath == p or relpath.startswith(p + "/"):
            return p
    return None


def hits(root: Path, paths: list[str], patterns: list[str] | None = None) -> list[tuple[str, str]]:
    """(relative path, pattern) for each of `paths` a guard pattern covers, in order, without repeats."""
    patterns = load(root) if patterns is None else patterns
    out: list[tuple[str, str]] = []
    if not patterns:
        return out
    for path_s in paths:
        r = rel(root, path_s)
        if r is None:
            continue
        p = match(r, patterns)
        if p and (r, p) not in out:
            out.append((r, p))
    return out


def record_paths(rec: dict) -> list[str]:
    """Every file a post record says the call changed: Bash checkpoints, and the 'after' entries."""
    args = rec.get("args") if isinstance(rec.get("args"), dict) else {}
    out = [c.get("path") for c in args.get("checkpoints") or [] if isinstance(c, dict)]
    out += [e.get("path") for e in args.get("after") or [] if isinstance(e, dict)]
    return [p for p in out if isinstance(p, str)]


def warning(found: list[tuple[str, str]], run: str = "rewindagents") -> str:
    files = ", ".join(r for r, _ in found)
    first = found[0][0]
    return (f"rewindagents: the agent just changed a guarded file: {files}. "
            f"Put it back: `{run} undo --only {first}` (its history: `{run} history {first}`).")


def agent_note(found: list[tuple[str, str]]) -> str:
    files = ", ".join(r for r, _ in found)
    return (f"The user has marked {files} as guarded (rewindagents guard): they do not want an agent to change "
            f"it. Tell the user what you changed in it and why, and do not change it again unless they ask.")
