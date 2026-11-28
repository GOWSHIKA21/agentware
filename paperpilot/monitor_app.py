"""
Streamlit Minimal Monitoring Interface for PaperPilot.
Reads real persisted state from SQLite database and audit logs.
Includes active run status, progress, metrics, and a real Kill Switch.
"""
import json
import os
import streamlit as st
import pandas as pd
from pathlib import Path
from datetime import datetime

from paperpilot.config import settings
from paperpilot.database import Database

st.set_page_config(
    page_title="PaperPilot Monitor",
    page_icon="🎓",
    layout="wide"
)

st.title("🎓 PaperPilot - Autonomous Research Monitor")
st.markdown("Track 3: Research & Study | Real-time agent status, library, and audit trail.")

db = Database(settings.db_path)

# Sidebar - Controls & Kill Switch
st.sidebar.header("Agent Controls")
st.sidebar.markdown(f"**Database:** `{settings.db_path}`")

# Kill Switch Control
st.sidebar.subheader("Safety & Kill Switch")
if st.sidebar.button("🚨 TRIGGER EMERGENCY KILL SWITCH", type="primary"):
    settings.ensure_directories()
    kill_file = settings.data_dir / "kill_switch"
    kill_file.touch()
    st.sidebar.error("EMERGENCY KILL SWITCH ACTIVATED! Active run will abort safely.")

if (settings.data_dir / "kill_switch").exists():
    st.sidebar.warning("Kill switch file is currently ACTIVE.")
    if st.sidebar.button("Reset Kill Switch"):
        (settings.data_dir / "kill_switch").unlink(missing_ok=True)
        st.sidebar.success("Kill switch reset.")
        st.rerun()

# Overview Metrics
runs = db.get_all_runs()
papers = db.get_papers(limit=100)

col1, col2, col3, col4 = st.columns(4)
with col1:
    st.metric("Total Executions", len(runs))
with col2:
    completed_runs = sum(1 for r in runs if r.get("status") == "COMPLETED")
    st.metric("Completed Runs", completed_runs)
with col3:
    st.metric("Library Papers", len(papers))
with col4:
    last_status = runs[0]["status"] if runs else "N/A"
    st.metric("Latest Status", last_status)

# Tabs
tab_runs, tab_papers, tab_notes, tab_audit = st.tabs([
    "📊 Execution Runs",
    "📚 Research Library",
    "📝 Research Notes",
    "🔍 Audit Trail"
])

with tab_runs:
    st.subheader("Historical Runs")
    if runs:
        df_runs = pd.DataFrame(runs)
        st.dataframe(
            df_runs[[
                "run_id", "topic", "status", "start_time", "end_time",
                "discovered_count", "newly_saved_count", "duplicate_count", "failure_count"
            ]],
            use_container_width=True
        )
    else:
        st.info("No runs recorded yet. Execute `paperpilot run <topic>` in your terminal.")

with tab_papers:
    st.subheader("Persisted Academic Papers")
    if papers:
        for p in papers:
            with st.expander(f"[{p['paper_id']} v{p['version']}] {p['title']}"):
                st.markdown(f"**Authors:** {p['authors']}")
                st.markdown(f"**Published:** {p['published']} | **Updated:** {p.get('updated', 'N/A')}")
                st.markdown(f"**Source URL:** [{p['url']}]({p['url']}) | **PDF:** [PDF Link]({p.get('pdf_url', '')})")
                st.markdown("**Abstract:**")
                st.write(p["summary"])
    else:
        st.info("No papers saved yet.")

with tab_notes:
    st.subheader("Generated Abstract-Based Research Notes")
    if runs:
        selected_run = st.selectbox("Select Run ID", [r["run_id"] for r in runs])
        notes = db.get_notes_for_run(selected_run)
        if notes:
            for n in notes:
                st.markdown(n["content_markdown"])
                st.divider()
        else:
            st.info("No notes found for this run.")
    else:
        st.info("No runs available.")

with tab_audit:
    st.subheader("Audit Event Logs")
    master_log = settings.log_dir / "events.jsonl"
    if master_log.exists():
        events = []
        with open(master_log, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        events.append(json.loads(line))
                    except Exception:
                        pass
        if events:
            # Show latest 50 events
            events_rev = list(reversed(events[-50:]))
            df_ev = pd.DataFrame(events_rev)
            st.dataframe(df_ev[["timestamp", "run_id", "event_type", "execution_mode", "outcome", "duration_ms"]], use_container_width=True)
            st.json(events_rev[0])
    else:
        st.info("No audit logs found yet.")
