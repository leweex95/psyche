"""Opt-in live-provider harness scaffold for R3.1 evaluation.

Disabled by default; requires PSYCHE_EVAL_LIVE=1 and explicit authorization.
"""

from __future__ import annotations

import os


def main():
    if os.environ.get("PSYCHE_EVAL_LIVE") != "1":
        print("Live evaluation disabled. Set PSYCHE_EVAL_LIVE=1 to enable (requires authorization).")
        return 2
    print("Live R3.1 harness scaffold: no live call performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
