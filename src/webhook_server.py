"""FastAPI webhook receiver for n8n event-driven email & tender processing."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from src.ai_triage import analyze_email
from src.territorial_mapper import load_json, map_territory

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGIONS_MAP = load_json(PROJECT_ROOT / "data" / "mock_regions.json")
TEAM_ROSTER = load_json(PROJECT_ROOT / "data" / "mock_team.json")

app = FastAPI(
    title="TenderPulse AI Webhook API",
    version="1.0.0",
    description="Event-driven endpoint triggered by n8n Gmail/IMAP hooks.",
)


class IncomingEmailEvent(BaseModel):
    message_id: str = Field(..., examples=["msg-rfp-2026-001"])
    sender: str = Field(..., alias="from", examples=["przetargi@infra-budowa.example"])
    subject: str
    body: str
    received_at: str = "2026-12-13T10:00:00Z"
    has_attachments: bool = False
    force_mock: bool = False

    model_config = {"populate_by_name": True}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "tenderpulse-ai"}


@app.post("/webhook/process-email")
def process_email_webhook(event: IncomingEmailEvent) -> dict[str, Any]:
    """Classify incoming email via AI, route to regional PH/WS, and return structured row."""
    payload = {
        "message_id": event.message_id,
        "from": event.sender,
        "subject": event.subject,
        "body": event.body,
        "received_at": event.received_at,
        "has_attachments": event.has_attachments,
    }
    triage = analyze_email(payload, force_mock=event.force_mock)

    if not triage.is_relevant:
        return {
            "accepted": False,
            "triage": asdict(triage),
            "routing": None,
        }

    routing = map_territory(
        triage.voivodeship,
        triage.county,
        triage.equipment_category,
        REGIONS_MAP,
        TEAM_ROSTER,
    )
    return {
        "accepted": True,
        "triage": asdict(triage),
        "routing": asdict(routing),
        "sheet_row": {
            "ID": triage.message_id,
            "Source": f"RFP Email ({triage.ai_mode})",
            "Title": triage.title,
            "Category": triage.equipment_category,
            "CPV": triage.cpv_guess,
            "Voivodeship": triage.voivodeship,
            "County": triage.county,
            "Deadline": triage.submission_deadline,
            "WinScore": triage.win_probability_score,
            "RiskFlags": ", ".join(triage.risk_flags),
            "PH": routing.ph_code,
            "WS": routing.ws_code,
        },
    }
