"""Fixed local subprocess worker. This is not a general code-execution endpoint."""
import json
from pathlib import Path
import sys

from dobar_quant.data import DataError
from .jobs import run_local_job


def main():
    if len(sys.argv) != 2:
        raise SystemExit(2)
    path = Path(sys.argv[1])
    if path.stat().st_size > 12 * 1024 * 1024:
        raise SystemExit(2)
    try:
        request = json.loads(path.read_text())
        if set(request) != {"job_type", "payload"}:
            raise DataError("INVALID_RESEARCH_INPUT", "Invalid request fields")
        result = run_local_job(request["job_type"], request["payload"])
        print(json.dumps({"ok": True, "result": result}, allow_nan=False))
    except DataError as exc:
        print(json.dumps({"ok": False, "code": exc.code}))


if __name__ == "__main__":
    main()
