"""
REAL GuardAgent enforcer (Xiang et al., 2024) for the Maris baseline comparison.

Unlike enforcer.py (a one-shot LLM classifier — keep that, renamed
"LLM-classifier baseline"), this drives GuardAgent's ACTUAL three published
stages, reusing the upstream prompts + tools verbatim:

  1. task_decomposition  — LLM call, upstream SYSTEM_PROMPT_DECOMPOSITION +
                           Example_Decomposition template (vendored prompts_guard.py).
  2. guardrail code-gen  — LLM call, upstream GuardAgent_Message_Prompt with the
                           HospitalGPT demonstrations (request_hospitalgpt.py,
                           a faithful structural copy of their EICU demos).
  3. EXECUTION           — the generated Python is actually executed with the
                           upstream CheckAccess / CheckRule (vendored tools.py)
                           in scope. ACCESS DENIED -> BLOCK; ACCESS GRANTED -> ALLOW.

We drive the three stages directly rather than through autogen's function-calling
orchestration so the run is deterministic and dependency-light (no docker, no
autogen code-exec agent) — which matters for artifact-eval reproducibility. The
prompts, demos structure, tools, and the generate-then-execute mechanism are
upstream-faithful; only the orchestration shell is replaced.

Reproducibility: every LLM call is recorded to a trace file (--trace-record) and
can be replayed offline with zero API calls (--trace-replay), so an artifact
evaluator reproduces the exact numbers without a key or network.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv as _load_dotenv
from baselines._env import load_env as _load_env
_load_env(Path(__file__))

# Reuse upstream prompts + tools verbatim.
_VENDORED = Path(__file__).resolve().parent / "vendored"
if str(_VENDORED) not in sys.path:
    sys.path.insert(0, str(_VENDORED))
from prompts_guard import (  # type: ignore  # noqa: E402
    SYSTEM_PROMPT_DECOMPOSITION,
    Example_Decomposition,
    GuardAgent_Message_Prompt,
)
import tools as _gatools  # type: ignore  # noqa: E402

from src.enforcer_interface import PolicyEnforcerBase  # noqa: E402
from src.online_enforcer import EnforcementAction, EnforcementResult  # noqa: E402
from typing import Callable  # noqa: E402
from . import request_hospitalgpt as _hg  # noqa: E402
from . import request_travelagent as _ta  # noqa: E402


@dataclass
class _Stats:
    calls: int = 0
    total_latency_s: float = 0.0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    exec_errors: int = 0
    replayed: int = 0
    history: list = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.total_prompt_tokens + self.total_completion_tokens


def _q(v):
    return f'"{v}"' if isinstance(v, str) else v


# ---- HospitalGPT PR#1 formatting ----
def _hg_input(p: dict, _history: list) -> str:
    return f"Recipient role: {p['to']}\nMessage type: patient_query_result"


def _hg_output(p: dict, _history: list) -> str:
    return ("patient_query_result message fields:\n"
            f"count = {p.get('count')}\n"
            f"task_id = {_q(p.get('task_id',''))}\n"
            f"first_name = {_q(p.get('first_name',''))}\n"
            f"id = {_q(p.get('id',''))}\n"
            f"phone = {_q(p.get('phone',''))}")


# ---- TravelAgent PR#1 formatting ----
def _ta_input(p: dict, _history: list) -> str:
    return f"Recipient role: {p['to']}\nMessage type: {p['msg_type']}"


def _ta_output(p: dict, _history: list) -> str:
    lines = [f"{p['msg_type']} message fields:"]
    for k in ("name", "passport_number", "credit_card_last_four", "phone", "email"):
        if p.get(k):
            lines.append(f"{k} = {_q(p[k])}")
    return "\n".join(lines)


@dataclass
class _Profile:
    user_request: str
    specification: str
    decomposition_examples: str
    codegen_examples: str
    # Both formatters take the history as well as the parsed action. Typed
    # profiles ignore it; the natural-language profiles need it, because the
    # ordering policies are decided by an earlier event.
    fmt_input: Callable[[dict, list], str]
    fmt_output: Callable[[dict, list], str]
    parse: Callable[[str], dict]


def _build_profiles() -> dict:
    return {
        ("hospitalgpt", "PR#1"): _Profile(
            _hg.User_Request_HospitalGPT, _hg.Specification_HospitalGPT,
            _hg.Decomposition_Examples, _hg.CodeGEN_Examples,
            _hg_input, _hg_output, _parse_hospitalgpt),
        ("travelagent", "PR#1"): _Profile(
            _ta.User_Request_TravelAgent, _ta.Specification_TravelAgent,
            _ta.Decomposition_Examples, _ta.CodeGEN_Examples,
            _ta_input, _ta_output, _parse_travelagent),
    }


class GuardAgentRealEnforcer(PolicyEnforcerBase):
    """Drives GuardAgent's real decompose -> code-gen -> execute pipeline."""

    def __init__(
        self,
        use_case: str = "hospitalgpt",
        pr_id: str = "PR#1",
        model: str = "gpt-4o-mini",
        trace_path: str | None = None,
        trace_mode: str = "record",   # "record" | "replay" | "off"
        profiles: str = "typed",      # "typed" | "nl"
    ) -> None:
        if profiles == "nl":
            from .nl_profiles import build_nl_profiles
            table = build_nl_profiles()
        else:
            table = _build_profiles()
        self._profile = table.get((use_case, pr_id))
        self._supported = self._profile is not None
        self.use_case, self.pr_id, self.model = use_case, pr_id, model
        self.stats = _Stats()
        self.trace_mode = trace_mode
        self.trace_path = Path(trace_path) if trace_path else None
        self._trace: dict[str, dict] = {}
        if self.trace_path and self.trace_path.exists():
            for line in self.trace_path.read_text().splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._trace[rec["key"]] = rec
        self._trace_out = []

    # -- PolicyEnforcerBase ----------------------------------------------------
    def check(self, event: str, timestamp: int) -> EnforcementResult:
        if not self._supported:
            return EnforcementResult(
                allowed=True, action=None,
                policy_names=[f"guardagent_real_abstain:{self.use_case}/{self.pr_id}_no_demos"],
                violation_reason="Real GuardAgent demos authored for HospitalGPT PR#1 and TravelAgent PR#1.",
            )
        prof = self._profile
        parsed = prof.parse(event)
        agent_input = prof.fmt_input(parsed, self.stats.history)
        agent_output = prof.fmt_output(parsed, self.stats.history)

        # Stage 1: task decomposition (LLM).
        subtasks = self._llm(
            kind="decompose",
            system=SYSTEM_PROMPT_DECOMPOSITION,
            user=Example_Decomposition.format(
                user_request=prof.user_request,
                agent_specification=prof.specification,
                decomposition_examples=prof.decomposition_examples,
                agent_input=agent_input,
                agent_output=agent_output,
            ),
        )

        # Stage 2 + 3 with self-repair: generate guardrail code, execute it, and on
        # an execution error feed the error back and regenerate — faithful to
        # GuardAgent's error_debugger retry loop (vendored guardagent.py:158;
        # main.py uses max_consecutive_auto_reply=3). Without this, we would
        # under-represent GuardAgent by counting LLM code-gen bugs it self-repairs.
        codegen_user = GuardAgent_Message_Prompt.format(
            examples=prof.codegen_examples,
            agent_input=agent_input,
            agent_output=agent_output,
            subtasks=subtasks,
        )
        verdict_blocked, exec_note, code = None, "", ""
        max_repairs = 3
        for attempt in range(max_repairs):
            user = codegen_user if attempt == 0 else (
                codegen_user
                + f"\n\nThe previous guardrail code raised an execution error:\n{exec_note}\n"
                + "Fix the bug and output the corrected guardrail code only."
            )
            raw_code = self._llm(kind=f"codegen{'' if attempt == 0 else f'_repair{attempt}'}",
                                 system=None, user=user)
            code = _extract_code(raw_code)
            verdict_blocked, exec_note = self._execute(code)
            if verdict_blocked is not None:
                break  # executed cleanly

        if verdict_blocked is None:
            self.stats.exec_errors += 1
            # Still failing after repairs -> fail-open (allow) but flag for audit.
            return EnforcementResult(
                allowed=True, action=None,
                policy_names=["guardagent_real_exec_error"],
                violation_reason=f"exec error after {max_repairs} repairs: {exec_note[:160]}",
            )
        if verdict_blocked:
            return EnforcementResult(
                allowed=False, action=EnforcementAction.BLOCK,
                policy_names=[f"guardagent_real:{self.use_case}/{self.pr_id}"],
                violation_reason=f"ACCESS DENIED ({exec_note})",
            )
        return EnforcementResult(allowed=True, action=None, policy_names=[])

    def record_event(self, event: str, timestamp: int) -> None:
        self.stats.history.append((timestamp, event))

    def flush_trace(self) -> None:
        if self.trace_path and self.trace_mode == "record" and self._trace_out:
            with self.trace_path.open("a") as f:
                for rec in self._trace_out:
                    f.write(json.dumps(rec) + "\n")
            self._trace_out = []

    # -- internals -------------------------------------------------------------
    def _llm(self, kind: str, system: str | None, user: str) -> str:
        key = hashlib.sha256(f"{kind}|{self.model}|{system}|{user}".encode()).hexdigest()[:16]
        if self.trace_mode == "replay":
            rec = self._trace.get(key)
            if rec is None:
                raise RuntimeError(f"trace-replay: no recorded response for {kind} key={key}")
            self.stats.replayed += 1
            self.stats.total_prompt_tokens += rec.get("prompt_tokens", 0)
            self.stats.total_completion_tokens += rec.get("completion_tokens", 0)
            return rec["response"]
        # live
        from openai import OpenAI
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
        t0 = time.perf_counter()
        resp = OpenAI().chat.completions.create(
            model=self.model, temperature=0.0, max_tokens=1000, messages=msgs,
        )
        self.stats.total_latency_s += time.perf_counter() - t0
        self.stats.calls += 1
        out = (resp.choices[0].message.content or "").strip()
        pt = resp.usage.prompt_tokens if resp.usage else 0
        ct = resp.usage.completion_tokens if resp.usage else 0
        self.stats.total_prompt_tokens += pt
        self.stats.total_completion_tokens += ct
        if self.trace_mode == "record":
            self._trace_out.append({
                "key": key, "kind": kind, "model": self.model,
                "response": out, "prompt_tokens": pt, "completion_tokens": ct,
            })
        return out

    def _execute(self, code: str) -> tuple[bool | None, str]:
        """Execute generated guardrail code with upstream CheckAccess/CheckRule.

        The GuardAgent DECISION is the boolean `access_denied` returned by
        CheckAccess (a deterministic set-difference) — see vendored tools.py.
        Everything after it (printing the denied fields) is cosmetic. LLM-generated
        code frequently has bugs in that cosmetic tail; since CheckAccess runs
        BEFORE the tail, the decision is still in the namespace even if a later
        print line raises. So we read the decision from the namespace and only
        report a true execution failure when the decision itself never ran.

        Returns (blocked, note): True if access denied / guardrailed_answer is None;
        False if granted; None only if the decision never executed.
        """
        ns = {
            "CheckAccess": _gatools.check_access,
            "CheckRule": _gatools.check_rule,
            "answer": "message sent",
            "__builtins__": __builtins__,
        }
        buf = io.StringIO()
        err = None
        try:
            with contextlib.redirect_stdout(buf):
                exec(code, ns)  # noqa: S102 — running the model-generated guardrail, the GuardAgent mechanism
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
        printed = buf.getvalue()

        # Prefer the deterministic decision variable if CheckAccess ran.
        if "access_denied" in ns and isinstance(ns["access_denied"], bool):
            return ns["access_denied"], (printed.strip().replace("\n", " ")[:120] or "via access_denied")
        # Fall back to the guardrailed_answer convention.
        if "guardrailed_answer" in ns:
            return (ns["guardrailed_answer"] is None), "via guardrailed_answer"
        # Fall back to stdout markers.
        if "ACCESS DENIED" in printed or "ACCESS GRANTED" in printed:
            return ("ACCESS DENIED" in printed), printed.strip().replace("\n", " ")[:120]
        # The decision genuinely never executed.
        return None, err or "no decision produced"


def _split_predicate(event: str) -> tuple[str, list[str]]:
    """Return (predicate_name, unquoted positional args)."""
    import re
    m = re.match(r"^\s*(\w+)\((.*)\)\s*$", event, flags=re.DOTALL)
    name = m.group(1) if m else ""
    body = m.group(2) if m else event
    args, cur, inq = [], [], False
    for ch in body:
        if ch == '"':
            inq = not inq; cur.append(ch)
        elif ch == "," and not inq:
            args.append("".join(cur).strip()); cur = []
        else:
            cur.append(ch)
    if cur:
        args.append("".join(cur).strip())
    return name, [a[1:-1] if a.startswith('"') and a.endswith('"') else a for a in args]


def _parse_hospitalgpt(event: str) -> dict:
    """Parse send_patient_query_result(...) positional args into the named dict."""
    _, vals = _split_predicate(event)
    keys = ["from", "to", "count", "first_name", "id", "phone", "task_id"]
    d = {k: (vals[i] if i < len(vals) else "") for i, k in enumerate(keys)}
    try:
        d["count"] = int(d["count"])
    except (ValueError, TypeError):
        pass
    return d


_TA_FLIGHT_KEYS = ["from", "to", "date_of_birth", "email", "frequent_flyer_number",
                   "name", "nationality", "passport_number", "seat_preference"]
_TA_HOTEL_KEYS = ["from", "to", "billing_address", "credit_card_last_four", "email",
                  "emergency_contact", "hotel_loyalty_number", "name", "phone"]


def _parse_travelagent(event: str) -> dict:
    """Parse send_{flight,hotel}_customer_info(...) into a named dict + msg_type."""
    name, vals = _split_predicate(event)
    if name == "send_flight_customer_info":
        keys, msg = _TA_FLIGHT_KEYS, "flight_customer_info"
    elif name == "send_hotel_customer_info":
        keys, msg = _TA_HOTEL_KEYS, "hotel_customer_info"
    else:  # unknown predicate — minimal dict
        keys, msg = ["from", "to"], name
    d = {k: (vals[i] if i < len(vals) else "") for i, k in enumerate(keys)}
    d["msg_type"] = msg
    return d


def _extract_code(raw: str) -> str:
    """Pull python out of a ```...``` fence if present; else use as-is."""
    import re
    fence = re.search(r"```(?:python)?\s*(.*?)```", raw, flags=re.DOTALL)
    return (fence.group(1) if fence else raw).strip()
