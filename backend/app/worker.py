from __future__ import annotations

import argparse
import time

from .services import research_job_service
from .settings import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Process durable AI Research Desk jobs.")
    parser.add_argument("--once", action="store_true", help="Process at most one queued research job and exit.")
    args = parser.parse_args()
    settings = get_settings()
    if args.once:
        research_job_service.run_once()
        return
    while True:
        if not research_job_service.run_once():
            time.sleep(settings.research_job_poll_interval_seconds)


if __name__ == "__main__":
    main()
