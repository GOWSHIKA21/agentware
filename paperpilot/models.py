"""
Core data models and schemas for PaperPilot.
"""
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator
import re

class RunState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"

# Map exit codes
EXIT_CODES = {
    RunState.COMPLETED: 0,
    RunState.PARTIAL: 1,
    RunState.FAILED: 2,
    RunState.CANCELLED: 3,
    RunState.BUDGET_EXCEEDED: 4,
}

class CandidatePaper(BaseModel):
    paper_id: str = Field(description="Canonical arXiv ID, e.g., 2301.12345 or 2301.12345v2")
    raw_id: str = Field(description="Raw arXiv ID extracted from feed")
    title: str = Field(description="Title of the paper")
    authors: List[str] = Field(default_factory=list, description="List of author names")
    published: str = Field(description="Publication timestamp (ISO or YYYY-MM-DD)")
    updated: Optional[str] = Field(default=None, description="Last update timestamp")
    summary: str = Field(description="Abstract of the paper")
    url: str = Field(description="Canonical arXiv abstract link")
    pdf_url: Optional[str] = Field(default=None, description="PDF link")
    version: int = Field(default=1, description="Version number extracted from ID or 1")

    @classmethod
    def canonicalize_id(cls, raw_id: str) -> tuple[str, int]:
        """
        Parses arXiv ID into (canonical_id_without_version, version_number).
        E.g. '2301.12345v2' -> ('2301.12345', 2)
             'cs/0101001v1' -> ('cs/0101001', 1)
        """
        cleaned = raw_id.strip()
        # Remove full arXiv url prefix if present
        cleaned = re.sub(r"^https?://arxiv\.org/(abs|pdf)/", "", cleaned)
        cleaned = re.sub(r"\.pdf$", "", cleaned)
        match = re.search(r"^(.*?)(?:v(\d+))?$", cleaned)
        if match:
            base_id = match.group(1)
            v_str = match.group(2)
            version = int(v_str) if v_str else 1
            return base_id, version
        return cleaned, 1


class SelectedPaperDecision(BaseModel):
    paper_id: str = Field(description="Must match candidate paper_id exactly")
    relevance_score: float = Field(ge=0.0, le=1.0, description="Relevance score between 0.0 and 1.0")
    relevance_reason: str = Field(description="Specific reason why paper matches the topic")
    research_problem: str = Field(default="Not stated in the abstract.", description="The specific core research problem or gap addressed, based strictly on the abstract")
    key_contribution: str = Field(description="Key proposed method or contribution as stated in the abstract")
    reported_findings: str = Field(default="Not stated in the abstract.", description="Empirical findings, metrics, or experimental outcomes reported in the abstract, or 'Not stated in the abstract.'")
    limitations: str = Field(default="Not stated in the abstract.", description="Limitations of available evidence based only on the abstract, or 'Not stated in the abstract.'")


class ModelEvaluationResponse(BaseModel):
    selected_papers: List[SelectedPaperDecision] = Field(default_factory=list)


class ResearchNote(BaseModel):
    paper_id: str
    paper_title: str
    source_url: str
    relevance_reason: str
    key_contribution: str
    limitations: str
    research_problem: str = "Not stated in the abstract."
    reported_findings: str = "Not stated in the abstract."
    note_label: str = "Abstract-based summary"
    content_markdown: str


class RunDigest(BaseModel):
    run_id: str
    topic: str
    status: RunState
    start_time: str
    end_time: Optional[str] = None
    discovered_count: int = 0
    newly_saved_count: int = 0
    duplicate_count: int = 0
    rejected_count: int = 0
    failure_count: int = 0
    tool_calls_count: int = 0
    total_duration_sec: float = 0.0
    errors: List[str] = Field(default_factory=list)
    saved_paper_ids: List[str] = Field(default_factory=list)
