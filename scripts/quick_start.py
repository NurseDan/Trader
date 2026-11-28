#!/usr/bin/env python3
"""Retired legacy command. No broker/model imports or network activity."""
import argparse


def main():
    parser = argparse.ArgumentParser(description="Legacy command retired. Use python main.py demo for offline simulation.")
    parser.parse_args()
    parser.exit(2, "LEGACY_EXECUTION_DISABLED: run python main.py doctor or demo.\n")


if __name__ == "__main__":
    main()
