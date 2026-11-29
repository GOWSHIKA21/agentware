"""
Command Line Interface for PaperPilot.
"""
import argparse
import sys
import uuid
from pathlib import Path

from paperpilot.agent import PaperPilotAgent
from paperpilot.config import settings
from paperpilot.models import EXIT_CODES, RunState

def main():
    parser = argparse.ArgumentParser(
        prog="paperpilot",
        description="PaperPilot - Autonomous Academic Research Agent"
    )
    subparsers = parser.add_subparsers(dest="command", help="Sub-commands")

    # Run command
    run_parser = subparsers.add_parser("run", help="Run research cycle for a topic")
    run_parser.add_argument("topic", type=str, help="Research topic, e.g. 'Low-power VLSI physical design'")
    run_parser.add_argument("--max-candidates", type=int, default=10, help="Max candidate papers to fetch")
    run_parser.add_argument("--max-selected", type=int, default=5, help="Max papers to select for research notes")
    run_parser.add_argument("--mock", action="store_true", help="Run with mock LLM and test heuristics")
    run_parser.add_argument("--run-id", type=str, default=None, help="Custom Run ID")

    # Status / List command
    status_parser = subparsers.add_parser("status", help="Show past runs or check a specific run")
    status_parser.add_argument("--run-id", type=str, default=None, help="Run ID to inspect")

    # Cancel command (Kill switch)
    cancel_parser = subparsers.add_parser("cancel", help="Signal kill switch to stop an active run")
    cancel_parser.add_argument("run_id", type=str, nargs="?", default="kill_switch", help="Specific Run ID to cancel, or global")

    # Export notes command
    export_parser = subparsers.add_parser("export", help="Export research notes to markdown or terminal")
    export_parser.add_argument("--run-id", type=str, default=None, help="Run ID to export notes for")

    # Trace command
    trace_parser = subparsers.add_parser("trace", help="Inspect chronological audit events for a run")
    trace_parser.add_argument("--run-id", type=str, default=None, help="Run ID to inspect trace for (defaults to latest)")
    trace_parser.add_argument("--json", action="store_true", help="Print raw JSONL events instead of formatted summary")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    if args.command == "cancel":
        settings.ensure_directories()
        if args.run_id == "kill_switch":
            kill_file = settings.data_dir / "kill_switch"
        else:
            kill_file = settings.data_dir / f"kill_{args.run_id}"
        kill_file.touch()
        print(f"[PaperPilot] Kill switch activated. Created {kill_file}")
        sys.exit(0)

    if args.command == "status":
        from paperpilot.database import Database
        db = Database(settings.db_path)
        if args.run_id:
            run = db.get_run(args.run_id)
            if not run:
                print(f"Run {args.run_id} not found.")
                sys.exit(1)
            print("--- Run Summary ---")
            for k, v in run.items():
                print(f"  {k}: {v}")
        else:
            runs = db.get_all_runs()
            print(f"Total recorded runs: {len(runs)}")
            for r in runs[:10]:
                print(f"- [{r['run_id']}] Topic: '{r['topic']}' | Status: {r['status']} | Discovered: {r['discovered_count']} | Saved: {r['newly_saved_count']}")
        sys.exit(0)

    if args.command == "export":
        from paperpilot.database import Database
        db = Database(settings.db_path)
        if args.run_id:
            run = db.get_run(args.run_id)
            if not run:
                print(f"Run {args.run_id} not found.")
                sys.exit(1)
            notes = db.get_notes_for_run(args.run_id)
            if not notes:
                print(f"No research notes found for run '{args.run_id}'.")
                sys.exit(0)
        else:
            runs = db.get_all_runs()
            if not runs:
                print("No runs found.")
                sys.exit(0)
            latest_run = runs[0]
            latest_run_id = latest_run["run_id"]
            notes = db.get_notes_for_run(latest_run_id)
            if not notes:
                disc = latest_run.get("discovered_count", 0)
                dups = latest_run.get("duplicate_count", 0)
                if disc > 0 and dups == disc:
                    cause_msg = f" (all {disc} discovered candidates were filtered as duplicates)"
                elif latest_run.get("status") == "FAILED":
                    cause_msg = f" (run ended with status {latest_run.get('status')})"
                else:
                    cause_msg = ""
                print(f"No research notes found for latest run '{latest_run_id}'{cause_msg}.")
                print("Use 'python -m paperpilot.cli export --run-id <ID>' to inspect an earlier run, or 'python -m paperpilot.cli status' to list recorded runs.")
                sys.exit(0)
        
        print(f"Found {len(notes)} research notes:\n")
        for n in notes:
            print(n["content_markdown"])
            print("-" * 50)
        sys.exit(0)

    if args.command == "trace":
        from paperpilot.database import Database
        import json
        db = Database(settings.db_path)
        target_run_id = args.run_id
        if not target_run_id:
            runs = db.get_all_runs()
            if not runs:
                print("No runs found.")
                sys.exit(0)
            target_run_id = runs[0]["run_id"]

        log_file = settings.log_dir / f"audit_{target_run_id}.jsonl"
        if not log_file.exists():
            print(f"No audit trace file found for run '{target_run_id}' at {log_file}.")
            sys.exit(1)

        events = []
        with open(log_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        events.append(json.loads(line))
                    except Exception:
                        pass

        if getattr(args, "json", False):
            for ev in events:
                print(json.dumps(ev))
        else:
            print(f"=== Execution Trace for Run '{target_run_id}' ===")
            print(f"Log File: {log_file}\n")
            for ev in events:
                ts = ev.get("timestamp", "")
                etype = ev.get("event_type", "")
                tname = f" ({ev['tool_name']})" if ev.get("tool_name") else ""
                outcome = f" [{ev['outcome']}]" if ev.get("outcome") else ""
                det = ev.get("details", {})
                det_str = f" | {det}" if det else ""
                print(f"[{ts}] {etype}{tname}{outcome}{det_str}")
        sys.exit(0)

    if args.command == "run":
        # Override config parameters
        settings.max_candidates = args.max_candidates
        settings.max_selected = args.max_selected
        
        run_id = args.run_id or f"run_{uuid.uuid4().hex[:8]}"
        agent = PaperPilotAgent(cfg=settings, run_id=run_id, is_mock=args.mock)
        
        print(f"==================================================")
        print(f" PaperPilot: Autonomous Academic Research Agent")
        print(f" Run ID: {run_id}")
        print(f" Topic:  {args.topic}")
        print(f" Mode:   {'MOCK / HEURISTIC' if args.mock else settings.llm_provider.upper()}")
        print(f"==================================================")

        digest = agent.execute_run(args.topic)

        print("\n================== RUN DIGEST ==================")
        print(f" Final Status:     {digest.status.value}")
        print(f" Duration:         {digest.total_duration_sec}s")
        print(f" Discovered:       {digest.discovered_count}")
        print(f" Newly Saved:      {digest.newly_saved_count}")
        print(f" Duplicates:       {digest.duplicate_count}")
        print(f" Rejected/Invalid: {digest.rejected_count}")
        print(f" Failures:         {digest.failure_count}")
        print(f" Tool Calls:       {digest.tool_calls_count}")
        if digest.errors:
            print(f" Errors/Warnings:  {len(digest.errors)}")
            for err in digest.errors:
                print(f"   - {err}")
        print("================================================")

        exit_code = EXIT_CODES.get(digest.status, 2)
        sys.exit(exit_code)

if __name__ == "__main__":
    main()
