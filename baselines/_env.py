"""Locate and load the project's .env, wherever it happens to be.

The loaders here used to compute the path by walking up a fixed number of
directories. That silently broke when baselines/ moved out of the artifact
into the working repo: the same `parents[2]` expression started resolving to a
directory with no .env, so every enforcer fell through to whatever key was in
the shell.

Searching upward from the caller, then checking the sibling artifact, is
insensitive to that kind of move.
"""
from __future__ import annotations

from pathlib import Path

_CANDIDATE_SIBLINGS = ("maris-artifact",)


def find_dotenv(start: Path | None = None) -> Path | None:
    """Nearest .env at or above `start`, else one in a sibling artifact repo."""
    here = (start or Path(__file__)).resolve()
    for d in [here, *here.parents]:
        candidate = d / ".env"
        if candidate.is_file():
            return candidate
        for sib in _CANDIDATE_SIBLINGS:
            candidate = d / sib / ".env"
            if candidate.is_file():
                return candidate
    return None


def load_env(start: Path | None = None, override: bool = True) -> Path | None:
    """Load the nearest .env. Returns the path used, or None if none was found.

    override=True is deliberate and matches the previous behaviour: the shell
    may export a stale or proxy-pointed key, and the file is the source of
    truth.
    """
    path = find_dotenv(start)
    if path is None:
        return None
    try:
        from dotenv import load_dotenv
    except ImportError:
        return None
    load_dotenv(path, override=override)
    return path
