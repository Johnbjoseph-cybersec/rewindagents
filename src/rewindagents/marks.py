"""Marks: bookmarks in time. Drop a named point before you let an agent do something risky
(`mark before-refactor`), then jump straight back to it (`rewind-to before-refactor`) without working out a
step number. A mark is just a label for "session S, right after step N"; `rewind-to` hands that step to the
same machinery `rewind` uses, so every safety check (drift, a missing stored copy, a torn log) still applies.

Marks live in .rewindagents/marks.json -- a convenience pointer beside the log, not part of the tamper-evident
chain. They are per project and survive new steps: the step number a mark captured does not move when the agent
works on."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from . import log, rewind

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*$")      # a label, not a path or a number


class MarkError(rewind.RewindError):
    pass


class DamagedError(MarkError):
    """marks.json exists but cannot be read as marks: refuse to write over it (it may hold every mark)."""


class UnknownMark(MarkError):
    """A name that matches no mark: exit 1, like any other name that matches nothing (README exit codes)."""


def _store(log_path: str | Path) -> Path:
    return rewind.project_root(log_path) / ".rewindagents" / "marks.json"


def damaged(log_path: str | Path) -> str | None:
    """Why marks.json exists but cannot be used (bad JSON, not an object, unreadable), or None when it is fine
    or absent."""
    f = _store(log_path)
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text())
    except (ValueError, OSError) as e:
        return f"{f}: cannot be read ({e})"
    if not isinstance(data, dict) or not all(
            isinstance(m, dict) and isinstance(m.get("session"), str) and isinstance(m.get("step"), int)
            for m in data.values()):
        return f"{f}: is not a marks file (expected an object of name -> {{session, step}})"
    return None


def load(log_path: str | Path, strict: bool = False) -> dict:
    """Every mark. A damaged file reads as no marks, unless `strict`: then DamagedError, so that nothing
    writes a fresh file over marks that are still in it."""
    why = damaged(log_path)
    if why:
        if strict:
            raise DamagedError(f"{why}; nothing was changed. Fix the file, or move it aside to start with no "
                               f"marks, then run this again")
        return {}
    f = _store(log_path)
    return json.loads(f.read_text()) if f.is_file() else {}


def _save(log_path: str | Path, data: dict) -> None:
    f = _store(log_path)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    os.replace(tmp, f)


class ExistsError(MarkError):
    """The name is already a mark: `mark` never moves one silently (`--force` does)."""


def set_mark(log_path: str | Path, name: str, session: str | None = None, force: bool = False) -> dict:
    """Mark the current point of `session` (default: the session that wrote the last record). A name that is
    already a mark raises ExistsError unless `force`; then the result carries the old point as "moved_from"."""
    if not NAME.match(name or "") or name.isdigit():
        raise MarkError(f"'{name}' is not a usable mark name: use letters, digits, '.', '_' or '-', "
                        f"starting with a letter or digit (and not a bare number)")
    session = session or rewind.latest_session(log_path)
    if session is None:
        raise MarkError("nothing is recorded yet, so there is no point to mark")
    data = load(log_path, strict=True)
    old = data.get(name)
    if old is not None and not force:
        raise ExistsError(f"a mark named '{name}' already exists (step {old['step']} of session "
                          f"{old['session']}); nothing changed. Pick another name, or move it here with "
                          f"`mark --force {name}`")
    step = len(rewind.steps(log_path, session))
    recs = log.read(log_path)
    data[name] = {"session": session, "step": step, "head": log.head(log_path),
                  "seq": recs[-1]["seq"] if recs else 0, "created": time.time()}
    _save(log_path, data)
    return {**data[name], "moved_from": old} if old is not None else data[name]


def get(log_path: str | Path, name: str) -> dict:
    data = load(log_path, strict=True)
    if name not in data:
        have = ", ".join(sorted(data)) or "none yet"
        raise UnknownMark(f"no mark named '{name}' (marks: {have})")
    return data[name]


def seq_of(log_path: str | Path, m: dict) -> int:
    """The log record a mark was made after: everything recorded later, in any session, is what `rewind-to`
    takes back. Marks made before this was stored carry only the log head then; find that record."""
    if isinstance(m.get("seq"), int):
        return m["seq"]
    if m.get("head") == log.GENESIS:
        return 0
    for r in log.read(log_path):
        if r.get("hash") == m.get("head"):
            return r["seq"]
    # the record is gone (the log was replaced): fall back to the marked step of its own session
    st = rewind.steps(log_path, m["session"])
    return st[m["step"] - 1]["seq"] if 0 < m["step"] <= len(st) else 0


def remove(log_path: str | Path, name: str) -> None:
    data = load(log_path, strict=True)
    if name not in data:
        have = ", ".join(sorted(data)) or "none yet"
        raise UnknownMark(f"no mark named '{name}' (marks: {have})")
    del data[name]
    _save(log_path, data)


def listing(log_path: str | Path) -> list[dict]:
    """Every mark, newest first, each with whether its step still exists in its session."""
    data = load(log_path)
    out = []
    for name, m in data.items():
        steps = len(rewind.steps(log_path, m["session"]))
        out.append({"name": name, **m, "live": m["step"] <= steps, "session_steps": steps})
    return sorted(out, key=lambda m: m["created"], reverse=True)
