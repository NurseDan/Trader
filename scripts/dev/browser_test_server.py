"""Disposable local browser-test server with the real production Engine.

This explicit test-only entry uses a known token for automation. The production
CLI always creates a fresh cryptographically random per-process token.
"""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from dobar_quant.api import create_app
from dobar_quant.service import LocalService


def main():
    parser = ArgumentParser()
    parser.add_argument("--test-only", action="store_true", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--static-dir", type=Path, required=True)
    args = parser.parse_args()
    if not (args.static_dir / "index.html").is_file():
        raise SystemExit("Build apps/web before running the browser integration test.")
    with TemporaryDirectory(prefix="dobar-browser-test-") as directory:
        service = LocalService.build(Path(directory), count=180, replay_interval=0.03)
        app = create_app(service, port=args.port, static_dir=args.static_dir.resolve(),
                         token="browser-test-only-control-token-not-for-production")
        try:
            uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning",
                        access_log=False, proxy_headers=False)
        finally:
            service.close()


if __name__ == "__main__":
    main()
