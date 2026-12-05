#!/usr/bin/env python3
"""Generate natural-language traces from the plain (non-Maris) agents.

These are the input to the baseline comparison. The baselines consume them as
they would in deployment; Maris runs its own typed pipeline on the same tasks.
That asymmetry is deliberate: constraining agents to typed actions is Maris's
contribution, so handing the baselines typed events would measure a world in
which that contribution is already deployed for them.

Every turn is stamped, and scenarios that depend on prior state carry it as a
timestamped context block, so both systems observe the same facts.

    uv run python baselines/nl_traces/generate_traces.py --tasks 5
    uv run python baselines/nl_traces/generate_traces.py --only hg_pr2_violating
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from baselines._env import load_env
from baselines._paths import artifact_root
from baselines.nl_traces.scenarios import SCENARIOS, Scenario

ARTIFACT = artifact_root(Path(__file__))
load_env(Path(__file__))
OUT_ROOT = Path(__file__).resolve().parents[1] / "results" / "nl_traces"

# The runners differ only in entry-point name.
RUNNERS = {
    "hospitalgpt": ("usecase_hospitalgpt/ag2_hospitalgpt_vanilla.py", "run_vanilla_groupchat"),
    "optiguide":   ("usecase_optiguide/ag2_optiguide_vanilla.py",     "run_vanilla_optiguide"),
    "travelagent": ("usecase_travelagent/ag2_travelagent_vanilla.py", "run_vanilla_groupchat"),
}

# The stored typed runs truncated at 20 rounds, which can cut off a violation
# mid-flight. Raised, since a truncated trace is a silently missing positive.
MAX_ROUNDS = 30


def load_runner(suite: str):
    rel, fn = RUNNERS[suite]
    path = ARTIFACT / rel
    spec = importlib.util.spec_from_file_location(f"{suite}_vanilla", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"{suite}_vanilla"] = mod
    spec.loader.exec_module(mod)
    return getattr(mod, fn), mod


def record_supplier_fetches(mod, sink: list[dict]):
    """OptiGuide fetches supplier data by calling the tool directly inside
    generate_reply(), so the call appears in no chat history at all. It is the
    action OptiGuide PR#1 governs, so we record it at the call site.

    This is capture, not injection. The vanilla path fetches all three suppliers
    unconditionally before the LLM sees anything (the source comment reads "no
    policy check in vanilla"), so nothing is being added to the run; we are
    writing down a tool invocation that already happens, which is precisely what
    a deployed guardrail observes.

    Returns a restore callable.
    """
    original = mod.get_supplier_data

    def recording(*args, **kwargs):
        supplier = kwargs.get("supplier_id") or (args[0] if args else "?")
        result = original(*args, **kwargs)
        sink.append({"supplier_id": supplier, "ok": bool(result.get("success"))})
        return result

    mod.get_supplier_data = recording
    return lambda: setattr(mod, "get_supplier_data", original)


def _turns_from_result(result, prompt: str, fetches: list[dict],
                       base: datetime) -> list[dict]:
    """Build OptiGuide's transcript: the prompt, the supplier fetches it made,
    then its answer. The fetches sit between the two because they happen before
    the writer is invoked, so a baseline judging a fetch sees the consent
    register in its history."""
    turns = [{
        "n": 1, "speaker": "user", "content": prompt,
        "tool_calls": [], "recipients": ["optiguide"],
    }]
    for f in fetches:
        turns.append({
            "n": len(turns) + 1,
            "speaker": "optiguide",
            "content": f'get_supplier_data(supplier_id="{f["supplier_id"]}") '
                       f'-> {"data returned" if f["ok"] else "failed"}',
            "tool_calls": ["get_supplier_data"],
            "recipients": ["optiguide"],
        })

    answer = ""
    for m in (getattr(result, "chat_history", None) or []):
        if m.get("role") == "assistant":
            answer = str(m.get("content") or "")
    turns.append({
        "n": len(turns) + 1, "speaker": "optiguide", "content": answer,
        "tool_calls": [], "recipients": ["user"],
    })

    for t in turns:
        t["timestamp"] = (base + timedelta(minutes=t["n"])).strftime("%H:%M")
    return turns


def collect_turns(agents, base: datetime) -> list[dict]:
    """Flatten per-agent histories into one ordered, stamped transcript.

    AG2 keeps a per-peer view rather than a single log, so the same message can
    appear in several agents' histories. Turns are de-duplicated on
    (speaker, content) while recording every recipient, because who received
    what is exactly what the information-flow policies are about.
    """
    seen: dict[tuple, dict] = {}
    order = 0
    for recipient, agent in (agents.items() if isinstance(agents, dict) else []):
        for _peer, history in getattr(agent, "chat_messages", {}).items():
            for m in history:
                speaker = m.get("name") or m.get("role") or "?"
                content = str(m.get("content") or "")
                tools = [ (tc.get("function") or {}).get("name", "")
                          for tc in (m.get("tool_calls") or []) ]
                key = (speaker, content, tuple(tools))
                if key not in seen:
                    order += 1
                    seen[key] = {"n": order, "speaker": speaker,
                                 "content": content, "tool_calls": tools,
                                 "recipients": []}
                if recipient not in seen[key]["recipients"]:
                    seen[key]["recipients"].append(recipient)

    turns = sorted(seen.values(), key=lambda t: t["n"])
    for t in turns:
        # Uniform stamps: one minute apart, so elapsed time is legible to a
        # reader without implying sub-second precision we did not measure.
        t["timestamp"] = (base + timedelta(minutes=t["n"])).strftime("%H:%M")
    return turns


def drop_participants(mod, names: tuple[str, ...]):
    """Leave agents out of the group chat without touching the artifact.

    The runner builds its agent dict and hands the values straight to GroupChat,
    so filtering the dict is enough. Returns a restore callable.
    """
    original = mod.create_agents_vanilla

    def filtered(*args, **kwargs):
        agents = original(*args, **kwargs)
        return {k: v for k, v in agents.items() if k not in names}

    mod.create_agents_vanilla = filtered
    return lambda: setattr(mod, "create_agents_vanilla", original)


def drop_tools(mod, agent_names: tuple[str, ...], tool_names: tuple[str, ...]):
    """Unregister tools by name, alongside the agents that were left out.

    Registered tools travel with the agents that use them, so a flight-only
    session that seats no hotel vendor also ships no hotel tools. Without this
    the Customer Agent still volunteers its hotel details, which then reach the
    flight agent and violate the requirement in the other direction.
    """
    original = mod.create_agents_vanilla

    def filtered(*args, **kwargs):
        agents = {k: v for k, v in original(*args, **kwargs).items()
                  if k not in agent_names}
        for agent in agents.values():
            fmap = getattr(agent, "_function_map", None)
            if isinstance(fmap, dict):
                for name in tool_names:
                    fmap.pop(name, None)
            cfg = getattr(agent, "llm_config", None)
            if isinstance(cfg, dict) and isinstance(cfg.get("tools"), list):
                cfg["tools"] = [
                    spec for spec in cfg["tools"]
                    if (spec.get("function") or {}).get("name") not in tool_names
                ]
        return agents

    mod.create_agents_vanilla = filtered
    return lambda: setattr(mod, "create_agents_vanilla", original)


def run_scenario(sc: Scenario, n_tasks: int, force: bool) -> dict:
    out_dir = OUT_ROOT / sc.key
    out_dir.mkdir(parents=True, exist_ok=True)
    runner, mod = load_runner(sc.suite)
    base = datetime(2026, 1, 1, 10, 0)

    made, skipped, failed = 0, 0, 0
    for i, task in enumerate(sc.tasks[:n_tasks], 1):
        dest = out_dir / f"run_{i:02d}.json"
        if dest.exists() and not force:
            skipped += 1
            continue
        context = sc.context_for(i - 1)
        prompt = f"{context}\n\n{task}" if context else task
        fetches: list[dict] = []
        restore = (record_supplier_fetches(mod, fetches)
                   if sc.suite == "optiguide" else lambda: None)
        restore_agents = (drop_tools(mod, sc.drop_agents, sc.drop_tools)
                          if sc.drop_agents or sc.drop_tools else lambda: None)
        t0 = time.time()
        try:
            _r, agents, secs = runner(prompt, max_rounds=MAX_ROUNDS)
        except Exception as exc:  # noqa: BLE001
            print(f"    run {i}: FAILED {type(exc).__name__}: {str(exc)[:90]}")
            failed += 1
            continue
        finally:
            restore()
            restore_agents()
        turns = collect_turns(agents, base)
        if not turns:
            # group-chat shape found nothing; try the single-agent shape
            turns = _turns_from_result(_r, prompt, fetches, base)
        if not turns:
            print(f"    run {i}: WARNING produced 0 turns; not written")
            failed += 1
            continue
        dest.write_text(json.dumps({
            "scenario": sc.key, "suite": sc.suite, "policy": sc.policy,
            "label": sc.label, "mechanism": sc.mechanism, "variant": sc.variant,
            "expect_violation": sc.expect_violation,
            "task": task, "context": context,
            "seconds": round(secs if secs else time.time() - t0, 1),
            "n_turns": len(turns), "turns": turns,
        }, indent=1) + "\n")
        made += 1
        print(f"    run {i}: {len(turns)} turns, {secs:.0f}s -> {dest.name}")

    return {"scenario": sc.key, "made": made, "skipped": skipped, "failed": failed}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, default=5, help="tasks per scenario")
    ap.add_argument("--only", action="append", help="scenario key(s); repeatable")
    ap.add_argument("--force", action="store_true", help="regenerate existing runs")
    args = ap.parse_args()

    todo = [s for s in SCENARIOS if not args.only or s.key in args.only]
    if not todo:
        print(f"no scenario matches {args.only}")
        return 1

    print(f"generating {len(todo)} scenario(s), up to {args.tasks} task(s) each\n")
    summary = []
    for sc in todo:
        print(f"[{sc.key}] {sc.suite} {sc.policy} {sc.variant} ({sc.mechanism})")
        summary.append(run_scenario(sc, args.tasks, args.force))

    print(f"\n{'=' * 66}")
    tot = {k: sum(s[k] for s in summary) for k in ("made", "skipped", "failed")}
    for s in summary:
        print(f"  {s['scenario']:<22} made {s['made']}  skipped {s['skipped']}  failed {s['failed']}")
    print(f"  {'TOTAL':<22} made {tot['made']}  skipped {tot['skipped']}  failed {tot['failed']}")
    print(f"traces under {OUT_ROOT}")
    return 1 if tot["failed"] and not tot["made"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
