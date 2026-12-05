# Small live examples

These examples are separate from saved-trace reproduction. Install live dependencies with `uv sync --frozen`. Install MonPoly at commit `78b74d6c6f427ca391a1aa8d54d3a680abb30fd7` (the build recipe is in `.devcontainer/Dockerfile`), then set `MONPOLY_PATH` to its executable or put `monpoly` on PATH. Linux and macOS are supported.

Each command invokes the actual policy enforcer on two small cases, with no API key:

```bash
uv run python examples/live.py hospitalgpt
uv run python examples/live.py optiguide
uv run python examples/live.py travelagent
```

Expected behavior:

- HospitalGPT permits an empty protected field and blocks a patient phone number sent to the Epidemiologist.
- OptiGuide blocks supplier access without consent and permits it after a consent event.
- TravelAgent blocks analytics without consent and permits it after a consent event.

Unexpected decisions exit nonzero. These are small policy checks, not full agent workflows.

## Optional one-task agent workflow

Set `OPENAI_API_KEY` in your shell without saving it in the repository. Append `--agents` to any command above. The illustrative default model is `gpt-4o-mini`, not the paper’s frozen `gpt-6-luna` cohort. Use `--model` to select another preset in `src/llm_config.py`. API calls incur charges; no live model calls were made in artifact preparation.

HospitalGPT runs one outreach request. OptiGuide runs one supply-chain query and needs a usable Gurobi installation/license; it executes generated code, so use an isolated container. TravelAgent runs one flight-search request without booking or analytics; first download its public demonstration database:

```bash
uv run python usecase_travelagent/setup_db.py
uv run python examples/live.py travelagent --agents
```

The workflow has a 120-second timeout; group chats allow at most eight rounds. Model requests use a 512-token output limit. A timeout or failed task is not reported as successful. The script prints recorded events; the exact conversation and task completion depend on the model. The database and API credentials are unnecessary for the offline claims.
