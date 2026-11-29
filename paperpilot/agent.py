"""
Autonomous PaperPilot Agent Orchestrator.
Coordinates:
1. Search
2. Validate & Canonicalize
3. Check Idempotency / Deduplicate
4. Model Evaluation & Schema Validation
5. Abstract-based Notes Generation
6. Atomic Persistence (SQLite)
7. Verification Read-back
8. Structured Digest & Exit State
"""
import os
import signal
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from paperpilot.arxiv_client import ArxivClient
from paperpilot.config import Settings, settings
from paperpilot.database import Database
from paperpilot.logger import AuditLogger
from paperpilot.model_client import ModelClient
from paperpilot.models import (
    CandidatePaper,
    EXIT_CODES,
    ResearchNote,
    RunDigest,
    RunState,
    SelectedPaperDecision
)

class PaperPilotAgent:
    def __init__(
        self,
        cfg: Optional[Settings] = None,
        run_id: Optional[str] = None,
        is_mock: bool = False
    ):
        self.config = cfg or settings
        self.config.ensure_directories()
        self.run_id = run_id or f"run_{uuid.uuid4().hex[:10]}"
        self.db = Database(self.config.db_path)
        
        # Determine effective provider and execution mode
        # If is_mock is True, mock overrides configuration
        if is_mock or self.config.llm_provider == "mock":
            self.effective_provider = "mock"
            self.effective_model = "heuristic"
            self.execution_mode = "MOCK"
        else:
            self.effective_provider = self.config.llm_provider
            self.effective_model = self.config.llm_model
            self.execution_mode = "LIVE"

        self.logger = AuditLogger(
            log_dir=self.config.log_dir,
            run_id=self.run_id,
            execution_mode=self.execution_mode,
            provider=self.effective_provider,
            model=self.effective_model
        )
        
        self.arxiv_client = ArxivClient(
            timeout=self.config.timeout_seconds,
            max_retries=self.config.max_retries,
            backoff_factor=self.config.backoff_factor
        )
        self.model_client = ModelClient(
            provider=self.effective_provider,
            api_key=self.config.llm_api_key if self.effective_provider != "mock" else "",
            model=self.effective_model,
            base_url=self.config.llm_base_url,
            timeout=self.config.timeout_seconds
        )

        self._cancelled = False
        self._tool_calls = 0
        self._start_time = 0.0

        # Wire up OS signal handling for graceful cancellation
        self._setup_signals()

    def _setup_signals(self) -> None:
        def _handle_signal(signum, frame):
            print(f"\n[PaperPilot] Received shutdown signal ({signum}). Requesting cancellation...")
            self.cancel()

        try:
            signal.signal(signal.SIGINT, _handle_signal)
            signal.signal(signal.SIGTERM, _handle_signal)
        except (ValueError, AttributeError):
            pass

    def cancel(self) -> None:
        self._cancelled = True

    def check_kill_switch(self) -> bool:
        """
        Checks both memory flag and filesystem kill switch file.
        Allows external process/UI to cancel run by touching / creating data/kill_<run_id> or data/kill_switch.
        """
        if self._cancelled:
            return True
        kill_file_run = self.config.data_dir / f"kill_{self.run_id}"
        kill_file_global = self.config.data_dir / "kill_switch"
        if kill_file_run.exists() or kill_file_global.exists():
            self._cancelled = True
            return True
        return False

    def _track_tool_call(self, tool_name: str, inputs: dict) -> Tuple[bool, Optional[str]]:
        """
        Checks budget before executing a tool call. Returns (is_allowed, error_reason).
        """
        if self.check_kill_switch():
            return False, "CANCELLED"
            
        elapsed = time.time() - self._start_time
        if elapsed > self.config.timeout_seconds:
            return False, "BUDGET_EXCEEDED (Time)"

        self._tool_calls += 1
        if self._tool_calls > self.config.max_tool_calls:
            return False, "BUDGET_EXCEEDED (Tool Calls)"

        self.logger.log_event(
            event_type="TOOL_CALL_START",
            tool_name=tool_name,
            inputs=inputs
        )
        return True, None

    def execute_run(self, topic: str) -> RunDigest:
        """
        Executes a complete autonomous cycle.
        """
        self._start_time = time.time()
        start_iso = datetime.now(timezone.utc).isoformat()
        digest = RunDigest(
            run_id=self.run_id,
            topic=topic,
            status=RunState.RUNNING,
            start_time=start_iso
        )

        # 1. Recover any stale runs from previous crashes
        stale_runs = self.db.recover_stale_runs()
        if stale_runs:
            self.logger.log_event(
                event_type="STALE_RUNS_RECOVERED",
                details={"recovered_run_ids": stale_runs}
            )

        # 2. Acquire run lock to prevent overlapping runs
        if not self.db.acquire_lock(self.run_id):
            msg = "Could not acquire run lock. Another run is currently active."
            self.logger.log_event(
                event_type="LOCK_FAILED",
                outcome="FAILED",
                error_category="CONCURRENCY_LOCK",
                details={"error": msg}
            )
            digest.status = RunState.FAILED
            digest.errors.append(msg)
            return digest

        # 3. Create run record in SQLite
        try:
            self.db.create_run(self.run_id, topic)
            self.logger.log_event(
                event_type="RUN_STARTED",
                inputs={"topic": topic, "max_candidates": self.config.max_candidates}
            )

            # Step 1: Search arXiv
            allowed, stop_reason = self._track_tool_call("arxiv_search", {"topic": topic})
            if not allowed:
                return self._finalize_run(digest, self._map_stop_reason(stop_reason))

            search_start = time.time()
            candidates = []
            parse_errors = []
            try:
                candidates, parse_errors = self.arxiv_client.search_papers(
                    topic=topic,
                    max_results=self.config.max_candidates
                )
                self.logger.log_event(
                    event_type="TOOL_CALL_END",
                    tool_name="arxiv_search",
                    outcome="SUCCESS",
                    duration_ms=(time.time() - search_start) * 1000,
                    details={
                        "discovered": len(candidates),
                        "discovered_ids": [c.paper_id for c in candidates],
                        "parse_errors": parse_errors
                    }
                )
            except Exception as e:
                self.logger.log_event(
                    event_type="TOOL_CALL_END",
                    tool_name="arxiv_search",
                    outcome="FAILURE",
                    duration_ms=(time.time() - search_start) * 1000,
                    error_category="NETWORK_OR_API",
                    details={"error": str(e)}
                )
                digest.failure_count += 1
                digest.errors.append(f"ArXiv search failed: {e}")
                return self._finalize_run(digest, RunState.FAILED)

            digest.discovered_count = len(candidates)
            if parse_errors:
                digest.errors.extend(parse_errors)

            if not candidates:
                self.logger.log_event(
                    event_type="NO_CANDIDATES_FOUND",
                    details={"topic": topic}
                )
                return self._finalize_run(digest, RunState.COMPLETED)

            # Step 2: Deduplication against SQLite and intra-batch normalization
            batch_candidates: dict[str, CandidatePaper] = {}
            for cand in candidates:
                base_id, ver = CandidatePaper.canonicalize_id(cand.paper_id)
                exists, existing_ver = self.db.is_paper_present(base_id)
                if exists and ver <= existing_ver:
                    digest.duplicate_count += 1
                    continue

                if base_id in batch_candidates:
                    prev_cand = batch_candidates[base_id]
                    _, prev_ver = CandidatePaper.canonicalize_id(prev_cand.paper_id)
                    if ver > prev_ver:
                        # Newer version supersedes older version in the same batch
                        batch_candidates[base_id] = cand
                    digest.duplicate_count += 1
                else:
                    batch_candidates[base_id] = cand

            unseen_candidates = list(batch_candidates.values())

            if digest.duplicate_count > 0:
                self.logger.log_event(
                    event_type="CANDIDATES_DEDUPLICATED",
                    details={
                        "total_candidates": len(candidates),
                        "duplicates_filtered": digest.duplicate_count,
                        "unseen_count": len(unseen_candidates)
                    }
                )

            if not unseen_candidates:
                self.logger.log_event(
                    event_type="ALL_CANDIDATES_DUPLICATE",
                    details={"total_duplicates": digest.duplicate_count}
                )
                return self._finalize_run(digest, RunState.COMPLETED)

            # Step 3: Model Evaluation
            allowed, stop_reason = self._track_tool_call("model_evaluation", {"candidate_count": len(unseen_candidates)})
            if not allowed:
                return self._finalize_run(digest, self._map_stop_reason(stop_reason))

            eval_start = time.time()
            decisions = []
            eval_errors = []
            try:
                decisions, eval_errors = self.model_client.evaluate_candidates(
                    topic=topic,
                    candidates=unseen_candidates,
                    max_selected=self.config.max_selected
                )
                self.logger.log_event(
                    event_type="TOOL_CALL_END",
                    tool_name="model_evaluation",
                    outcome="SUCCESS",
                    duration_ms=(time.time() - eval_start) * 1000,
                    details={
                        "selected_count": len(decisions),
                        "selected_paper_ids": [d.paper_id for d in decisions],
                        "rejected_count": len(eval_errors),
                        "validation_errors": eval_errors
                    }
                )
            except Exception as e:
                self.logger.log_event(
                    event_type="TOOL_CALL_END",
                    tool_name="model_evaluation",
                    outcome="FAILURE",
                    duration_ms=(time.time() - eval_start) * 1000,
                    error_category="MODEL_EVALUATION",
                    details={"error": str(e)}
                )
                digest.failure_count += 1
                digest.errors.append(f"Model evaluation failed: {e}")
                return self._finalize_run(digest, RunState.PARTIAL if digest.newly_saved_count > 0 else RunState.FAILED)

            if eval_errors:
                digest.errors.extend(eval_errors)
                digest.rejected_count += len(eval_errors)

            if not decisions:
                if eval_errors:
                    # Model returned candidates but all were rejected due to schema/hallucination errors
                    self.logger.log_event(
                        event_type="ALL_DECISIONS_SCHEMA_INVALID",
                        details={"topic": topic, "rejection_reasons": eval_errors}
                    )
                    digest.failure_count += len(eval_errors)
                    return self._finalize_run(digest, RunState.FAILED)
                else:
                    # Valid no-selection: model legitimately evaluated candidates and selected zero
                    self.logger.log_event(
                        event_type="NO_PAPERS_SELECTED",
                        details={"topic": topic}
                    )
                    return self._finalize_run(digest, RunState.COMPLETED)

            # Step 4: Generate Notes, Save to Database, Verify
            cand_dict = {c.paper_id: c for c in unseen_candidates}
            for dec in decisions:
                if self.check_kill_switch():
                    return self._finalize_run(digest, RunState.CANCELLED)

                paper = cand_dict.get(dec.paper_id)
                if not paper:
                    continue

                note = ModelClient.build_research_note(
                    paper,
                    dec,
                    is_mock=(self.effective_provider == "mock")
                )
                
                # Transactional save
                try:
                    is_new = self.db.save_paper_and_note(self.run_id, paper, note)
                    if is_new:
                        digest.newly_saved_count += 1
                    digest.saved_paper_ids.append(paper.paper_id)
                    self.logger.log_event(
                        event_type="RECORD_PERSISTED",
                        details={"paper_id": paper.paper_id, "is_new": is_new}
                    )

                    # Step 5: Read back and verify
                    self._verify_persisted_record(paper.paper_id, note)
                except Exception as e:
                    digest.failure_count += 1
                    digest.errors.append(f"Failed to persist {paper.paper_id}: {e}")

            # Determine final completion state
            final_state = RunState.COMPLETED
            if digest.failure_count > 0:
                final_state = RunState.PARTIAL

            return self._finalize_run(digest, final_state)

        finally:
            self.db.release_lock(self.run_id)

    def _verify_persisted_record(self, paper_id: str, expected_note: ResearchNote) -> None:
        """
        Reads back record from SQLite and verifies integrity.
        """
        base_id, _ = CandidatePaper.canonicalize_id(paper_id)
        exists, ver = self.db.is_paper_present(base_id)
        if not exists:
            raise RuntimeError(f"Verification failed: paper {base_id} not found in database")

        notes = self.db.get_notes_for_run(self.run_id)
        matching = [n for n in notes if n["paper_id"] == base_id]
        if not matching:
            raise RuntimeError(f"Verification failed: note for paper {base_id} not found in database")

        self.logger.log_event(
            event_type="VERIFICATION_SUCCESS",
            details={"paper_id": base_id, "notes_verified": len(matching)}
        )

    def _map_stop_reason(self, reason: Optional[str]) -> RunState:
        if reason and "BUDGET_EXCEEDED" in reason:
            return RunState.BUDGET_EXCEEDED
        return RunState.CANCELLED

    def _finalize_run(self, digest: RunDigest, state: RunState) -> RunDigest:
        digest.status = state
        digest.end_time = datetime.now(timezone.utc).isoformat()
        digest.tool_calls_count = self._tool_calls
        digest.total_duration_sec = round(time.time() - self._start_time, 2)
        err_summary = "; ".join(digest.errors) if digest.errors else None

        self.db.update_run_status(
            run_id=self.run_id,
            status=state,
            discovered_count=digest.discovered_count,
            newly_saved_count=digest.newly_saved_count,
            duplicate_count=digest.duplicate_count,
            rejected_count=digest.rejected_count,
            failure_count=digest.failure_count,
            tool_calls_count=digest.tool_calls_count,
            error_summary=err_summary
        )

        self.logger.log_event(
            event_type="RUN_COMPLETED",
            outcome=state.value,
            duration_ms=digest.total_duration_sec * 1000,
            details=digest.model_dump()
        )
        return digest
