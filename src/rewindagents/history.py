"""One file's track through time. `history app.py` answers "when did this file get created, changed or
deleted, and by which step" -- the forensic view you reach for when an agent broke one file over several steps
and you want to scrub back to the version that worked. Read only; it points at `rewind N --only FILE` to put a
version back, so it adds no new restore path of its own."""
from __future__ import annotations

from pathlib import Path

from . import rewind


def file_history(log_path, path, session: str | None = None) -> tuple[list[dict], str]:
    """Every step that touched `path`, oldest first: in `session`, or in every session when it is None. Each
    row: session, step, tool, the kind of change, and the step's one-line summary. Returns (rows, the absolute
    path it traced)."""
    target = str(Path(path).resolve())

    def same(p) -> bool:          # the log may hold /var/... where resolve() gives /private/var/... (macOS)
        return bool(p) and (p == target or str(Path(p).resolve()) == target)

    root = rewind.project_root(log_path)
    rows: list[dict] = []
    for s in rewind.file_steps(log_path, session):
        cp = next((c for c in s.get("checkpoints") or [] if same(c.get("path"))), None)
        after = next((e for e in s.get("after") or [] if same(e.get("path"))), None)
        if cp is None and after is None:
            continue
        # An entry for a file over the size limit has "skipped" and no hash: before, sha256 is None (as for an
        # absent file); after, there is no "after" key at all (an absent file has "after": None).
        too_big = bool(cp is not None and cp.get("skipped")) or bool(after is not None and after.get("skipped"))
        absent_before = cp is not None and cp.get("sha256") is None and not cp.get("skipped")
        gone_after = after is not None and "after" in after and after["after"] is None
        if absent_before and not gone_after:
            change = "created (too big to checkpoint)" if too_big else "created"
        elif gone_after:
            change = "deleted"
        elif too_big:
            change = "changed (too big to checkpoint)"
        else:
            change = "modified"
        rows.append({"session": s["session"], "step": s["step"], "tool": s["tool"], "change": change,
                     "summary": rewind.summary(s, root=root)})
    return rows, target


def paths_under(log_path, directory, session: str | None = None) -> list[str]:
    """Absolute paths of the files under `directory` that some step created, changed or deleted (in `session`, or
    in any session when it is None), sorted. `history DIR` has no timeline of its own, so it names these."""
    top = Path(directory).resolve()
    found: set[str] = set()
    for s in rewind.file_steps(log_path, session):
        for e in (s.get("checkpoints") or []) + (s.get("after") or []):
            p = e.get("path")
            if p and Path(p).resolve() != top and Path(p).resolve().is_relative_to(top):
                found.add(str(Path(p).resolve()))
    return sorted(found)
