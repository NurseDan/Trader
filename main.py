#!/usr/bin/env python3
"""Safe local entrypoint. The former --live/hourly command is retired."""
from pathlib import Path
import sys


def main():
    # Checkout execution works before an editable install; this path contains no
    # package named alpaca, which would shadow the official SDK.
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from dobar_quant.cli import main as run
    return run()


if __name__ == "__main__":
    main()
