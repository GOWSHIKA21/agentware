# PaperPilot

**Autonomous Academic Research Agent for Agentware 2026 (Track 3: Research & Study)**

PaperPilot periodically discovers relevant academic papers from arXiv, evaluates them using structured LLM schemas or deterministic heuristics, updates an ACID SQLite reference library, generates source-linked research notes based strictly on abstracts, verifies its writes, produces structured audit trails, and halts cleanly.

---

## 1. System Requirements & Environment Setup

- **Python Version**: Python 3.11+ (Tested on Python 3.11.9, Windows PowerShell 5.1/7+)
- **Operating System**: Windows / Linux / macOS

### Installation (PowerShell)

```powershell
# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install required dependencies
python -m pip install -r requirements.txt
```

---

## 2. Configuration Variables

PaperPilot is configured via environment variables or a local `.env` file (copied from `.env.example`).

| Variable Name | Default Value | Description |
|---|---|---|
| `PAPERPILOT_LLM_PROVIDER` | `mock` | Model provider: `mock`, `openai`, or `gemini`. |
| `PAPERPILOT_LLM_API_KEY` | `""` | API key for the selected provider (leave blank for `mock`). |
| `PAPERPILOT_LLM_MODEL` | `gpt-4o-mini` | Model identifier (e.g., `gemini-3.5-flash-lite`, `gpt-4o-mini`). |
| `PAPERPILOT_LLM_BASE_URL` | `https://api.openai.com/v1` | Base URL for OpenAI-compatible endpoints. |
| `PAPERPILOT_DATA_DIR` | `data` | Directory where SQLite databases and kill switch files reside. |
| `PAPERPILOT_DB_PATH` | `data/paperpilot.db` | Path to the SQLite reference library database. |
| `PAPERPILOT_LOG_DIR` | `logs` | Directory for structured JSONL audit logs. |
| `PAPERPILOT_MAX_CANDIDATES`| `10` | Maximum candidate papers fetched from arXiv per cycle. |
| `PAPERPILOT_MAX_SELECTED` | `5` | Maximum papers selected for research note generation per run. |
| `PAPERPILOT_MAX_TOOL_CALLS`| `25` | Hard limit on external tool calls per run. |
| `PAPERPILOT_TIMEOUT_SECONDS`| `60` | Hard elapsed time limit per run in seconds. |

---

## 3. Execution Commands

### A. Mock / Test Workflow (Zero Credentials Required)
Executes a complete autonomous cycle using deterministic heuristic relevance scoring and real rate-limited arXiv API discovery:

```powershell
python -m paperpilot.cli run "Low-power VLSI physical design" --max-candidates 5 --max-selected 2 --mock
```

> **Network & Offline Behavior**:
> - **CLI Discovery**: The `run` command connects to the public arXiv API (`export.arxiv.org`) to fetch candidate preprints. In mock mode (`--mock`), model evaluation is 100% offline and deterministic with zero credentials.
> - **Automated Tests**: All automated tests (`python -m pytest tests -v`) and evaluation suites run **100% offline** using local fixtures with zero network egress.

### B. Live Run (Real Model Provider)
To execute with a real model, set the provider, model, and API key in the environment or `.env`:

```powershell
# Example: Gemini Live Run
$env:PAPERPILOT_LLM_PROVIDER="gemini"
$env:PAPERPILOT_LLM_MODEL="gemini-2.5-flash"
$env:PAPERPILOT_LLM_API_KEY="<YOUR_GEMINI_API_KEY>"
python -m paperpilot.cli run "quantum error correction" --max-candidates 5 --max-selected 2
```

### C. Inspecting Runs, Traces & Exporting Notes
```powershell
# List past recorded runs and summary statistics
python -m paperpilot.cli status

# Inspect a specific run ID
python -m paperpilot.cli status --run-id <RUN_ID>

# Inspect chronological execution trace for latest run (judge-readable event log)
python -m paperpilot.cli trace

# Inspect trace for a specific run ID (or output raw JSONL via --json)
python -m paperpilot.cli trace --run-id <RUN_ID>
python -m paperpilot.cli trace --run-id <RUN_ID> --json

# Export abstract-based research notes in Markdown format
python -m paperpilot.cli export --run-id <RUN_ID>
```
*Sample traces are available in [`docs/example_trace.md`](docs/example_trace.md) (sanitized live run) and [`docs/sample_mock_trace.jsonl`](docs/sample_mock_trace.jsonl) (mock run).*

### D. Emergency Kill Switch
To safely stop an active in-flight run from a second terminal:
```powershell
# Stop any active run
python -m paperpilot.cli cancel

# Or target a specific run
python -m paperpilot.cli cancel <RUN_ID>
```
The agent checks for cancellation before every tool call, between evaluation steps, and before atomic database writes.

### E. Autonomous Periodic Scheduler
Run PaperPilot unattended on a repeating schedule:
```powershell
# Run every 3600 seconds (1 hour)
python -m paperpilot.scheduler "Low-power VLSI" --interval 3600 --mock
```

### F. Monitoring Dashboard (Streamlit)
View the library, execution history, and structured audit events in real-time:
```powershell
streamlit run paperpilot/monitor_app.py
```

---

## 4. Permissions, Threat Model & Guardrails

- **Zero Arbitrary Execution**: PaperPilot does not execute retrieved code, inspect shell commands from abstracts, or follow external links. All retrieved text is treated strictly as untrusted data.
- **Network Boundaries**: Network calls are strictly confined to `export.arxiv.org`, `arxiv.org`, and configured model endpoints (`api.openai.com`, `generativelanguage.googleapis.com`).
- **Filesystem Boundaries**: Writes are restricted strictly to `data/` (SQLite database & lock files) and `logs/` (audit JSONL logs).
- **Strict Schema Enforcement**: Candidate papers and model decisions are validated using strict Pydantic schemas. Hallucinated paper IDs, missing required fields (such as `relevance_reason`), and unsupported keys are rejected.
- **Structured Note Grounding**: Research notes distinctly separate **Research Problem**, **Key Contribution**, **Reported Findings**, and **Limitations of Evidence** based strictly on the abstract text. When an abstract omits empirical findings or limitations, the note explicitly defaults to `"Not stated in the abstract."` rather than hallucinating metrics or conclusions. Mock-generated notes are prominently flagged as `Abstract-based summary [MOCK HEURISTIC - UNVERIFIED]`.
- **Budget Enforcements**: Runs enforce bounded tool call limits (`max_tool_calls`), elapsed run timeouts (`timeout_seconds`), and bounded exponential backoff with `Retry-After` adherence.
- **Concurrency & Idempotency**: SQLite transactions and file/database locks prevent overlapping runs from corrupting library tables. Re-running the agent on duplicate topics is completely idempotent.
- **Secret Redaction**: Bearer tokens, OpenAI `sk-` keys, and Google `AIza` keys are automatically masked as `[REDACTED]` before writing to structured JSONL logs.

---

## 5. Automated Tests

Run the full deterministic pytest suite:
```powershell
python -m pytest tests -v
```

Run the local safety and robustness tests:
```powershell
python -m paperpilot.trap_pack_eval
```

---

## 6. Known Limitations & Track 3 Scope

- **Abstract-Only Summaries**: PaperPilot generates notes exclusively from title and abstract metadata; it does not claim to have read or verified full-text PDFs or supplementary benchmarks.
- **Track 3 Capability Gap (Deadline Tracking)**: PaperPilot focuses on topic discovery, relevance evaluation, reference library curation, and note synthesis. It currently does not track conference/journal submission deadlines, CFP countdowns, or calendar schedules.
- **Official Trap Pack**: Official competition Trap Pack cases were not bundled with the initial repository. Local safety regression tests are provided in `paperpilot/trap_pack_eval.py` to validate defense against prompt injection, SQL injection, schema corruption, and budget limits.

## License

This project is licensed under the [MIT License](LICENSE).
