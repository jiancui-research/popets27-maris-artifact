"""Report saved API token usage without modifying or rerunning experiments."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean

TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


def verified_result(directory: Path) -> dict:
    result = json.loads((directory / "result.json").read_text())
    events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
    calls = [event for event in events if event["kind"] == "llm"]
    if len(calls) != result["llm_calls"]:
        raise ValueError(f"{directory.name}: LLM call count disagrees with journal")
    for call in calls:
        usage = call.get("usage")
        if not isinstance(usage, dict) or any(
            type(usage.get(key)) is not int or usage[key] < 0 for key in TOKEN_FIELDS
        ):
            raise ValueError(f"{directory.name}: missing or invalid API token usage")
        if usage["total_tokens"] != usage["prompt_tokens"] + usage["completion_tokens"]:
            raise ValueError(f"{directory.name}: input/output tokens do not sum to total")
    for key in TOKEN_FIELDS:
        if result["tokens"][key] != sum(call["usage"][key] for call in calls):
            raise ValueError(f"{directory.name}: saved {key} disagrees with journal")
    return result


def report(campaign: Path) -> str:
    manifest = json.loads((campaign / "manifest.json").read_text())
    groups = defaultdict(list)
    for trial in manifest["schedule"]:
        group = trial.get("arm") or f"{trial['suite']} / {trial['scenario']}"
        groups[group].append(trial)
    lines = [f"# Token cost: {campaign.name}", "",
             "API-reported tokens per completed task execution (input includes repeated context and prompts).",
             "All recorded LLM calls are included, including schema retries; these are not dollar costs.", "",
             "| Condition | Completed / planned | Invalid | Input/task | Output/task | Total/task | LLM calls/task |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    incomplete, invalid, total = 0, 0, 0
    for group, trials in sorted(groups.items()):
        results = [verified_result(campaign / trial["id"]) for trial in trials
                   if (campaign / trial["id"] / "result.json").exists()]
        errors = sum(not result["valid_run"] for result in results)
        incomplete += len(trials) - len(results)
        invalid += errors
        total += sum(result["tokens"]["total_tokens"] for result in results)
        values = [f"{mean(r['tokens'][key] for r in results):,.1f}" for key in TOKEN_FIELDS] if results else ["—"] * 3
        calls = f"{mean(r['llm_calls'] for r in results):.2f}" if results else "—"
        lines.append(f"| {group} | {len(results)} / {len(trials)} | {errors} | {' | '.join(values)} | {calls} |")
    lines += ["", f"Total tokens in completed executions: {total:,}."]
    if incomplete:
        lines += [f"PROVISIONAL: {incomplete} planned executions lack a result. Their token usage is not included."]
    if invalid:
        lines += [f"CAUTION: {invalid} invalid executions are included, not silently dropped; do not treat these as final comparison means."]
    lines += ["Do not pool different campaigns or compare them without matching tasks, settings, and stopping rules."]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    args = parser.parse_args()
    print(report(args.campaign))
