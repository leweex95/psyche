"""Opt-in live-provider harness scaffold for R4.1 longitudinal evaluation.

This harness is intentionally disabled by default. It requires explicit
authorization and the PSYCHE_EVAL_LIVE=1 environment variable. It does not
run unless both are present. Synthetic/offline evaluation remains the default.
"""

from __future__ import annotations

import os


def main():
    if os.environ.get("PSYCHE_EVAL_LIVE") != "1":
        print("Live evaluation disabled. Set PSYCHE_EVAL_LIVE=1 to enable (requires authorization).")
        return 2
    print("Live harness scaffold: wire a configured provider and run evals/longitudinal_r4_eval.py logic.")
    print("No live call performed by this scaffold.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
