"""Locate the Maris artifact repository, wherever it sits relative to us.

These scripts used to compute the artifact root as `Path(__file__).parent.parent`,
which was correct while baselines/ lived inside the artifact. After the split
into a working repo plus a separate artifact repo, that expression resolves to
the working repo instead, so every path built from it pointed at a directory
that does not exist. Nothing failed loudly; the scripts just looked in the
wrong place.

Identifying the artifact by a file that must be in it is insensitive to layout,
and to any future move.
"""
from __future__ import annotations

from pathlib import Path

# A file that exists in the artifact and nowhere else nearby.
_MARKER = Path("src") / "online_enforcer.py"
_SIBLINGS = ("maris-artifact",)


def artifact_root(start: Path | None = None) -> Path:
    """Return the artifact repository root.

    Looks for the marker at or above `start`, then in a sibling checkout.
    Raises rather than returning a wrong path, because silently resolving to
    the wrong directory is the failure mode this exists to prevent.
    """
    here = (start or Path(__file__)).resolve()
    for d in [here, *here.parents]:
        if (d / _MARKER).is_file():
            return d
        for sib in _SIBLINGS:
            if (d / sib / _MARKER).is_file():
                return d / sib
    raise RuntimeError(
        "could not locate the Maris artifact repository "
        f"(looked for {_MARKER} at or above {here}, and in {_SIBLINGS})"
    )


def baselines_root() -> Path:
    """This package's directory, regardless of how deeply a caller is nested."""
    return Path(__file__).resolve().parent
