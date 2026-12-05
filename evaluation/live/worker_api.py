"""Run one trial with the paper's unchanged worker.

MARIS_LIVE_TRANSPORT selects the model route: "api" (default) swaps in the
OpenAI API bridge; "subscription" keeps the paper's own ChatGPT-login bridge.

Usage (called by rerun.py): python worker_api.py <group directory> <trial id>
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "maris-artifact")]

from api_transport import configure  # noqa: E402
from baselines.prompt_policy import sandbox_runner  # noqa: E402
from baselines.subscription_evaluation import transport  # noqa: E402


def linux_execute(code: str) -> str | Exception:
    """Linux stand-in for the paper's macOS sandbox-exec runner.

    Same worker, limits and credential-free environment. Network is removed with
    an unprivileged namespace when the container permits it; otherwise the
    container is the remaining boundary (see the appendix's security notes).
    """
    with tempfile.TemporaryDirectory(prefix="maris-optiguide-") as name:
        scratch = Path(name).resolve()
        command = [sys.executable, str(Path(sandbox_runner.__file__).resolve()), "worker"]
        if shutil.which("unshare") and subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0:
            command = ["unshare", "-rn", *command]
        print(f"Generated-code isolation: {'network namespace' if command[0] == 'unshare' else 'process only'}",
              file=sys.stderr, flush=True)
        result = subprocess.run(
            command, input=code, text=True, capture_output=True, timeout=40, cwd=scratch,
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


# Must run before the worker imports SubscriptionBridge and execute by name.
route = os.environ.get("MARIS_LIVE_TRANSPORT", "api")
if route == "api":
    configure(transport, os.environ.get("MARIS_LIVE_MODEL", "gpt-6-luna"))
elif route != "subscription":
    raise SystemExit(f"Unknown MARIS_LIVE_TRANSPORT: {route}")
if not Path("/usr/bin/sandbox-exec").exists():
    sandbox_runner.execute = linux_execute

from baselines.subscription_evaluation import worker  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(worker.run(Path(sys.argv[1]).resolve(), sys.argv[2]))
