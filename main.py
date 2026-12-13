"""CLI entrypoint for TenderPulse AI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from src.pipeline import run_demo_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(
        description="TenderPulse AI — Event-Driven Construction Machinery Tender & RFP Pipeline"
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run full offline demo with synthetic Excel digest + mock RFP emails (no credentials needed)",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent
    load_dotenv(project_root / ".env")

    if args.mock:
        summary = run_demo_pipeline(project_root, force_mock=True)
        print("✅ TenderPulse AI (--mock) completed:")
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            "ℹ️  No live credentials configured. Run with `--mock` for local demo "
            "or start `uvicorn src.webhook_server:app`."
        )


if __name__ == "__main__":
    main()
