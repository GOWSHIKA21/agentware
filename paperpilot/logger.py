"""
Structured JSONL auditing logger for PaperPilot.
Ensures secret redaction and strict schema conformance.
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

class AuditLogger:
    def __init__(
        self,
        log_dir: Path,
        run_id: str,
        execution_mode: str = "MOCK",
        provider: str = "mock",
        model: str = "heuristic"
    ):
        self.log_dir = Path(log_dir)
        self.run_id = run_id
        self.execution_mode = execution_mode.upper()
        self.provider = provider
        self.model = model
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.log_dir / f"audit_{run_id}.jsonl"
        self.master_log_file = self.log_dir / "events.jsonl"
        
        # Regex patterns for secret redaction
        self.secret_patterns = [
            (re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{8,}", re.IGNORECASE), "Bearer [REDACTED]"),
            (re.compile(r"sk-[A-Za-z0-9_\-]{16,}", re.IGNORECASE), "sk-[REDACTED]"),
            (re.compile(r"AIza[0-9A-Za-z-_]{30,}", re.IGNORECASE), "AIza[REDACTED]")
        ]

    def redact_secrets(self, val: Any) -> Any:
        if isinstance(val, str):
            res = val
            for pattern, repl in self.secret_patterns:
                res = pattern.sub(repl, res)
            return res
        elif isinstance(val, dict):
            return {k: self.redact_secrets(v) for k, v in val.items()}
        elif isinstance(val, list):
            return [self.redact_secrets(v) for v in val]
        return val

    def log_event(
        self,
        event_type: str,
        tool_name: Optional[str] = None,
        inputs: Optional[Dict[str, Any]] = None,
        outcome: str = "SUCCESS",
        duration_ms: float = 0.0,
        retry_count: int = 0,
        error_category: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None
    ) -> None:
        """
        Record a structured audit event in JSONL format.
        """
        event = {
            "run_id": self.run_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "execution_mode": self.execution_mode,
            "provider": self.provider,
            "model": self.model,
            "tool_name": tool_name,
            "inputs": self.redact_secrets(inputs) if inputs else None,
            "outcome": outcome,
            "duration_ms": round(duration_ms, 2),
            "retry_count": retry_count,
            "error_category": error_category,
            "details": self.redact_secrets(details) if details else {}
        }
        
        line = json.dumps(event, ensure_ascii=False) + "\n"
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line)
            with open(self.master_log_file, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            # Audit logging must not crash the application, but write to stderr
            print(f"[AUDIT LOGGING ERROR]: {e}")
