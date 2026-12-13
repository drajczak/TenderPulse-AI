"""FastAPI webhook receiver for n8n event-driven email & tender processing."""

from __future__ import annotations

import hmac
import os
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from src.ai_triage import analyze_email
from src.territorial_mapper import load_json, map_territory

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGIONS_MAP = load_json(PROJECT_ROOT / "data" / "mock_regions.json")
TEAM_ROSTER = load_json(PROJECT_ROOT / "data" / "mock_team.json")

_PLACEHOLDER_SECRET = "change-me-in-production"  # noqa: S105

app = FastAPI(
    title="TenderPulse AI Webhook API",
    version="1.1.0",
    description="Event-driven endpoint triggered by n8n Gmail/IMAP hooks.",
)


def verify_webhook_secret(
    x_tenderpulse_secret: str | None = Header(default=None, alias="X-TenderPulse-Secret"),
) -> None:
    """Validate X-TenderPulse-Secret header against environment configuration."""
    allow_insecure = os.getenv("TENDERPULSE_ALLOW_INSECURE", "0").strip() == "1"
    configured_secret = os.getenv("TENDERPULSE_WEBHOOK_SECRET", "").strip()

    if not configured_secret or configured_secret == _PLACEHOLDER_SECRET:
        if allow_insecure:
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Webhook secret is not configured or still uses placeholder value. "
                "Set TENDERPULSE_WEBHOOK_SECRET (or TENDERPULSE_ALLOW_INSECURE=1 for local dev)."
            ),
        )

    if not x_tenderpulse_secret or not hmac.compare_digest(x_tenderpulse_secret, configured_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-TenderPulse-Secret header.",
        )


class IncomingEmailEvent(BaseModel):
    message_id: str = Field(..., examples=["msg-rfp-2026-001"])
    sender: str = Field(..., alias="from", examples=["przetargi@infra-budowa.example"])
    subject: str
    body: str
    received_at: str | None = None
    has_attachments: bool = False

    model_config = {"populate_by_name": True}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "tenderpulse-ai"}


@app.post("/webhook/process-email", dependencies=[Depends(verify_webhook_secret)])
def process_email_webhook(event: IncomingEmailEvent) -> dict[str, Any]:
    """Classify incoming email via AI, route to regional PH/WS, and return structured row."""
    received_at = event.received_at or datetime.now(UTC).isoformat()
    force_mock = os.getenv("TENDERPULSE_FORCE_MOCK", "0").strip() == "1"

    payload = {
        "message_id": event.message_id,
        "from": event.sender,
        "subject": event.subject,
        "body": event.body,
        "received_at": received_at,
        "has_attachments": event.has_attachments,
    }
    triage = analyze_email(payload, force_mock=force_mock)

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
    risk_flags = list(triage.risk_flags)
    if routing.is_fallback and "ROUTING_FALLBACK" not in risk_flags:
        risk_flags.append("ROUTING_FALLBACK")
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
            "RiskFlags": ", ".join(risk_flags),
            "PH": routing.ph_code,
            "WS": routing.ws_code,
        },
    }
