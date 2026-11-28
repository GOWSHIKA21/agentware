"""
Scheduler module for PaperPilot periodic unattended execution.
Enforces interval bounds, graceful stopping, and error resilience.
"""
import time
import sys
import threading
from datetime import datetime, timezone
from typing import Optional

from paperpilot.agent import PaperPilotAgent
from paperpilot.config import settings
from paperpilot.models import RunDigest, RunState

class PaperPilotScheduler:
    def __init__(
        self,
        topic: str,
        interval_seconds: int = 3600,
        max_runs: Optional[int] = None,
        is_mock: bool = False
    ):
        self.topic = topic
        self.interval_seconds = max(10, interval_seconds)  # Minimum 10 seconds interval
        self.max_runs = max_runs
        self.is_mock = is_mock
        self._stop_event = threading.Event()
        self.run_count = 0

    def stop(self) -> None:
        self._stop_event.set()

    def start(self) -> None:
        print(f"[PaperPilot Scheduler] Started for topic: '{self.topic}'")
        print(f"[PaperPilot Scheduler] Interval: {self.interval_seconds}s | Max runs: {self.max_runs or 'Infinite'}")

        while not self._stop_event.is_set():
            self.run_count += 1
            print(f"\n--- [Scheduler Run #{self.run_count}] Starting at {datetime.now(timezone.utc).isoformat()} ---")

            agent = PaperPilotAgent(cfg=settings, is_mock=self.is_mock)
            digest = agent.execute_run(self.topic)

            print(f"--- [Scheduler Run #{self.run_count}] Finished with status: {digest.status.value} (Saved: {digest.newly_saved_count}) ---")

            if self.max_runs and self.run_count >= self.max_runs:
                print(f"[PaperPilot Scheduler] Reached max runs ({self.max_runs}). Stopping scheduler.")
                break

            # Sleep in small slices to respond promptly to stop_event
            elapsed_sleep = 0.0
            while elapsed_sleep < self.interval_seconds and not self._stop_event.is_set():
                time.sleep(1.0)
                elapsed_sleep += 1.0

        print("[PaperPilot Scheduler] Stopped safely.")

def run_scheduler_cli():
    import argparse
    parser = argparse.ArgumentParser(description="PaperPilot Autonomous Scheduler")
    parser.add_argument("topic", type=str, help="Research topic")
    parser.add_argument("--interval", type=int, default=3600, help="Interval in seconds between runs (default: 3600)")
    parser.add_argument("--max-runs", type=int, default=None, help="Stop after N runs")
    parser.add_argument("--mock", action="store_true", help="Run in mock/test mode")
    args = parser.parse_args()

    scheduler = PaperPilotScheduler(
        topic=args.topic,
        interval_seconds=args.interval,
        max_runs=args.max_runs,
        is_mock=args.mock
    )
    try:
        scheduler.start()
    except KeyboardInterrupt:
        print("\n[PaperPilot Scheduler] Interrupted by user. Shutting down...")
        scheduler.stop()

if __name__ == "__main__":
    run_scheduler_cli()
