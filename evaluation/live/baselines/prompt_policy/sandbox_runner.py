"""Execute OptiGuide's generated code in a credential-free OS sandbox."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def profile(scratch: Path) -> str:
    readable = [sys.base_prefix, sys.prefix, str(scratch), str(Path(__file__).resolve())]
    reads = " ".join(f"(subpath {json.dumps(p)})" for p in readable)
    return ("(version 1) (allow default) (deny network*) "
            "(deny file-read-data (subpath \"/Library/Keychains\")) "
            f"(deny file-read-data (require-all (require-any (subpath \"/Users\") (subpath \"/private/var/folders\") (subpath \"/var/folders\") (subpath \"/private/tmp\") (subpath \"/tmp\") (subpath \"/private/var/root\")) (require-not (require-any {reads})))) "
            f"(deny file-write* (require-not (require-any (subpath {json.dumps(str(scratch))}) (literal \"/dev/null\"))))")


def execute(code: str) -> str | Exception:
    with tempfile.TemporaryDirectory(prefix="maris-optiguide-") as name:
        scratch = Path(name).resolve()
        result = subprocess.run(
            ["/usr/bin/sandbox-exec", "-p", profile(scratch), sys.executable,
             str(Path(__file__).resolve()), "worker"],
            input=code, text=True, capture_output=True, timeout=40, cwd=scratch,
            env={"PATH": "/usr/bin:/bin", "TMPDIR": str(scratch),
                 "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0"},
        )
        if result.returncode:
            raise RuntimeError(f"Sandbox worker failed ({result.returncode}): {result.stderr[-1200:]}")
        try:
            output = json.loads(result.stdout.rsplit("MARIS_RESULT=", 1)[1])
        except (ValueError, IndexError) as exc:
            raise RuntimeError("Sandbox worker did not return a result") from exc
        return Exception(output["error"]) if "error" in output else output["result"]


def worker() -> None:
    # Match the original executor's result convention, outside the API process.
    from gurobipy import GRB
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (10_000_000, 10_000_000))
    namespace = {"__builtins__": __builtins__}
    try:
        exec(sys.stdin.read(), namespace, namespace)
        model = namespace.get("m") or namespace.get("model")
        if model is None:
            raise ValueError("Model not found in namespace")
        if model.status == GRB.OPTIMAL:
            value = f"Optimization problem solved. The objective value is: {model.objVal}"
        elif model.status == GRB.INFEASIBLE:
            model.computeIIS()
            value = f"infeasible\nConflicting Constraints:\n{[c.ConstrName for c in model.getConstrs() if c.IISConstr]}"
        else:
            value = {GRB.UNBOUNDED: "unbounded", GRB.INF_OR_UNBD: "inf_or_unbound"}.get(
                model.status, f"Model Status: {model.status}")
        output = {"result": value}
    except Exception as exc:
        output = {"error": f"{type(exc).__name__}: {exc}"}
    print("MARIS_RESULT=" + json.dumps(output))


if __name__ == "__main__":
    worker()
