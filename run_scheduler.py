"""Publishing worker for Part 4. Keep it running (or run it from a scheduler) so videos go out on time.

    python run_scheduler.py              # check every 30 seconds until you press Ctrl+C
    python run_scheduler.py --once       # publish what is due now, then exit (for cron / Task Scheduler)

The web app also starts a worker while it is open; running this separately keeps publishing going
when the browser is closed. Both are safe together: each post is claimed by only one of them.
"""
from __future__ import annotations

import argparse
import logging
import time

from src.studio.scheduler import run_once
from src.studio.service import Studio


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=float, default=30.0)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    studio = Studio()
    while True:
        for post_id, status in run_once(studio):
            logging.info("post %s -> %s", post_id, status)
        if a.once:
            return 0
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())
