"""Read-only native Mac preflight. No installers, keys or global configuration."""
from __future__ import annotations

import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys


def command(arguments: list[str]) -> dict:
    executable = shutil.which(arguments[0])
    if executable is None:
        return {"available": False}
    try:
        result = subprocess.run([executable, *arguments[1:]], capture_output=True,
                                text=True, timeout=5, check=False)
        return {"available": True, "exit_code": result.returncode,
                "output": result.stdout.strip()[:2000]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": True, "error": type(exc).__name__}


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    facts = {"target": "Mac mini M4 / macOS arm64", "observed_os": platform.system(),
             "observed_architecture": platform.machine(), "python": platform.python_version(),
             "python_executable": sys.executable, "checkout": str(root),
             "disk_free_bytes": shutil.disk_usage(root).free,
             "native_target_detected": platform.system() == "Darwin" and platform.machine() == "arm64",
             "lifecycle_validation": "NOT_RUN", "credentials_read": False,
             "tools": {name: command([name, "--version"]) for name in ("uv", "node", "npm", "git", "codex")}}
    if platform.system() == "Darwin":
        facts["macos"] = command(["sw_vers"])
        facts["memory_bytes"] = command(["sysctl", "-n", "hw.memsize"])
        facts["cpu"] = command(["sysctl", "-n", "machdep.cpu.brand_string"])
    print(json.dumps(facts, indent=2))


if __name__ == "__main__":
    main()
