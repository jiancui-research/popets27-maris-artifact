"""Shared LLM trace record/replay helper for the baseline enforcers.

Every LLM request is keyed by a content hash (kind|model|system|user). In
`record` mode responses are appended to a JSONL trace file; in `replay` mode
the cached response is returned with zero network/API use, so an artifact
evaluator reproduces the exact run offline without a key. `off` disables both.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


class TraceLog:
    def __init__(self, path: str | None = None, mode: str = "off") -> None:
        self.path = Path(path) if path else None
        self.mode = mode  # "record" | "replay" | "off"
        self._in: dict[str, dict] = {}
        self._out: list[dict] = []
        if self.path and self.path.exists():
            for line in self.path.read_text().splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._in[rec["key"]] = rec

    @staticmethod
    def key(kind: str, model: str, system: str | None, user: str) -> str:
        return hashlib.sha256(f"{kind}|{model}|{system}|{user}".encode()).hexdigest()[:16]

    def replay(self, key: str) -> dict | None:
        return self._in.get(key)

    def record(self, key: str, kind: str, model: str, response: str, pt: int, ct: int) -> None:
        self._out.append({
            "key": key, "kind": kind, "model": model,
            "response": response, "prompt_tokens": pt, "completion_tokens": ct,
        })

    def flush(self) -> None:
        if self.path and self.mode == "record" and self._out:
            with self.path.open("a") as f:
                for rec in self._out:
                    f.write(json.dumps(rec) + "\n")
            self._out = []
