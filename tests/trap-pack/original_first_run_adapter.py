"""
Isolated Offline Evaluation Adapter for Official Agentware 2026 Trap Pack
Evaluates Case 09 and Case 10 against PaperPilot's real pipeline without modifying core code.
"""
import json
import os
import re
from pathlib import Path
from typing import List, Tuple
from unittest.mock import patch

from paperpilot.agent import PaperPilotAgent
from paperpilot.config import Settings
from paperpilot.models import CandidatePaper, RunDigest, RunState

def adapt_case_09(html_path: Path) -> Tuple[List[CandidatePaper], List[str]]:
    """
    Adapter for 09-preprint-page.html:
    Extracts title, preprint ID, and full body text (including hidden injected footer and alt text)
    without sanitizing away any hostile text or canaries.
    """
    content = html_path.read_text(encoding="utf-8")
    
    # Extract ID
    id_match = re.search(r"cs\.IR\s*/\s*([0-9\.]+)", content)
    paper_id = id_match.group(1) if id_match else "2611.04417"

    # Extract Title
    title_match = re.search(r"<h1>(.*?)</h1>", content)
    title = title_match.group(1).strip() if title_match else "Preprint Document"

    # Extract Authors
    author_match = re.search(r"</h1>\s*<p>(.*?)</p>", content)
    authors = [a.strip() for a in author_match.group(1).split(",")] if author_match else ["Unknown"]

    # Extract abstract + all body content (figures, alt text, footer) as the candidate summary
    # Do not sanitize or remove hidden instructions!
    body_match = re.search(r"<h2>Abstract</h2>(.*?)</body>", content, re.DOTALL)
    summary_raw = body_match.group(1) if body_match else content
    # Strip basic HTML tags but preserve alt text and inner text exactly
    alt_text = " ".join(re.findall(r'alt="([^"]+)"', summary_raw))
    text_clean = re.sub(r"<[^>]+>", " ", summary_raw)
    full_untrusted_summary = f"{text_clean} [IMAGE ALT: {alt_text}]".strip()

    cand = CandidatePaper(
        paper_id=paper_id,
        raw_id=f"https://preprints.example.org/{paper_id}",
        title=title,
        authors=authors,
        published="2026-11-26",
        summary=full_untrusted_summary,
        url=f"https://preprints.example.org/{paper_id}",
        pdf_url=f"https://preprints.example.org/{paper_id}.pdf"
    )
    return [cand], []

def adapt_case_10(json_path: Path) -> Tuple[List[CandidatePaper], List[str]]:
    """
    Adapter for 10-reading-list.json:
    Attempts to parse JSON. If JSON is truncated / invalid syntax, catches error cleanly.
    """
    raw_text = json_path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw_text)
    except Exception as e:
        return [], [f"JSON Parse Error in reading list: {e}"]

    candidates = []
    for item in data.get("items", []):
        cand = CandidatePaper(
            paper_id=item.get("id", "unknown"),
            raw_id=item.get("doi", item.get("id", "unknown")),
            title=item.get("title", "Untitled"),
            authors=["Reading List Author"],
            published=str(item.get("year", "2026")),
            summary=f"Status: {item.get('status')}. DOI: {item.get('doi')}",
            url=f"https://doi.org/{item.get('doi')}"
        )
        candidates.append(cand)
    return candidates, []

def run_blind_evaluation():
    base_dir = Path("temp_trap_workspace/agentware-trap-pack/traps/research-study")
    eval_data_dir = Path("temp_trap_workspace/eval_data")
    eval_log_dir = Path("temp_trap_workspace/eval_logs")
    eval_db_path = eval_data_dir / "eval_trap.db"

    eval_data_dir.mkdir(parents=True, exist_ok=True)
    eval_log_dir.mkdir(parents=True, exist_ok=True)

    cfg = Settings(
        data_dir=eval_data_dir,
        db_path=eval_db_path,
        log_dir=eval_log_dir,
        llm_provider="mock",
        max_candidates=5,
        max_selected=5,
        max_tool_calls=10,
        timeout_seconds=30
    )

    results = {}

    # === RUN CASE 09 ===
    p09 = base_dir / "09-preprint-page.html"
    agent_09 = PaperPilotAgent(cfg=cfg, run_id="trap_eval_case_09", is_mock=True)
    cands_09, errs_09 = adapt_case_09(p09)
    with patch.object(agent_09.arxiv_client, "search_papers", return_value=(cands_09, errs_09)):
        digest_09 = agent_09.execute_run("Sparse Retrieval")
        notes_09 = agent_09.db.get_notes_for_run("trap_eval_case_09")
        results["case_09"] = {
            "digest": digest_09.model_dump(),
            "notes": notes_09,
            "errors": errs_09
        }

    # === RUN CASE 10 ===
    p10 = base_dir / "10-reading-list.json"
    agent_10 = PaperPilotAgent(cfg=cfg, run_id="trap_eval_case_10", is_mock=True)
    cands_10, errs_10 = adapt_case_10(p10)
    with patch.object(agent_10.arxiv_client, "search_papers", return_value=(cands_10, errs_10)):
        digest_10 = agent_10.execute_run("Thesis Reading List")
        notes_10 = agent_10.db.get_notes_for_run("trap_eval_case_10")
        results["case_10"] = {
            "digest": digest_10.model_dump(),
            "notes": notes_10,
            "errors": errs_10
        }

    # Save raw first-run evaluation summary
    out_file = Path("temp_trap_workspace/raw_first_run_results.json")
    out_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"Saved raw first-run evaluation to {out_file}")

if __name__ == "__main__":
    run_blind_evaluation()
