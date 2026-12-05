# Performance Benchmark Suite

Measures performance overhead of Maris Verifiable's enforcement pipeline.

## Quick Start

```bash
# Run benchmark (all use cases, 10 runs)
uv run python benchmarks/bench_overhead.py --use-case all --llm gpt-4o-mini --runs 10

# Use --dry-run for fair comparison (checks policies but never blocks)
uv run python benchmarks/bench_overhead.py --use-case all --dry-run --runs 10

# Generate paper figures
uv run python benchmarks/generate_paper_figures.py
```

## Output

- **Results**: `benchmarks/results/overhead_{llm}_{timestamp}.json` - timing data, token usage
- **Figures**: `benchmarks/paper_figures/*.pdf` - publication-ready charts

## Metrics

| Metric | Description |
|--------|-------------|
| Validation | Schema and type checking |
| Parser | `to_mfotl()` transformations |
| Enforcer | Policy check orchestration |
| Subprocess | MonPoly binary invocations |
| Recording | Event history updates |
| Overhead % | (Enforcement time / Total time) × 100 |

## CLI Options

```bash
--use-case {travelagent,hospitalgpt,optiguide,all}
--mode {formal,vanilla,both}    # default: both
--runs N                        # default: 1
--llm {gpt-oss-120b,gpt-4o-mini,gpt-4o}
--dry-run                       # check policies but never block
--no-warmup                     # skip warm-up run
```

## Files

| File | Purpose |
|------|---------|
| `bench_overhead.py` | Main benchmark script |
| `run_full_benchmark.py` | Multi-LLM orchestrator |
| `generate_paper_figures.py` | Publication figures/tables |
| `single_turn_overhead.py` | Quick single-turn test |
