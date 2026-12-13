"""FastAPI webhook receiver for n8n event-driven email & tender processing."""

from __future__ import annotations

import hmac
import os
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile, status
from pydantic import BaseModel, Field

from src.ai_triage import analyze_email
from src.pipeline import ProcessedTender, parse_excel_digest, to_sheet_row
from src.territorial_mapper import load_json, map_territory

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGIONS_MAP = load_json(PROJECT_ROOT / "data" / "mock_regions.json")
TEAM_ROSTER = load_json(PROJECT_ROOT / "data" / "mock_team.json")

_PLACEHOLDER_SECRET = "change-me-in-production"  # noqa: S105
_MAX_DIGEST_BYTES = 10 * 1024 * 1024  # 10 MB

app = FastAPI(
    title="TenderPulse AI Webhook API",
    version="1.1.0",
    description="Event-driven endpoint triggered by n8n Gmail hooks.",
)


def verify_webhook_secret(
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> None:
    """Validate optional X-Webhook-Secret header against environment configuration."""
    configured_secret = os.getenv("TENDERPULSE_WEBHOOK_SECRET", "").strip()
    if not configured_secret or configured_secret == _PLACEHOLDER_SECRET:
        return

    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, configured_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Webhook-Secret header.",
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
    received_at = event.received_at or datetime.now(timezone.utc).isoformat()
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

    if triage.classification == "TENDER_DIGEST_XLS":
        return {
            "accepted": False,
            "triage": asdict(triage),
            "routing": None,
            "note": (
                "In this demo, Excel tender digests are processed via the batch pipeline "
                "(`python main.py --mock`) or uploaded to /webhook/process-digest, "
                "not /webhook/process-email."
            ),
            "next_step": "POST attachment to /webhook/process-digest",
        }

    if not triage.is_relevant or triage.classification != "DIRECT_RFP_INVITATION":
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

    tender = ProcessedTender(
        tender_id=triage.message_id,
        source=f"direct_rfp_ai ({triage.ai_mode})",
        title=triage.title,
        category=triage.equipment_category,
        cpv=triage.cpv_guess,
        voivodeship=triage.voivodeship,
        county=triage.county,
        deadline=triage.submission_deadline,
        ph_code=routing.ph_code,
        ph_email=routing.ph_email,
        ws_code=routing.ws_code,
        cc_emails=list(routing.cc_emails),
        win_score=triage.win_probability_score,
        risk_flags=risk_flags,
        link=f"mailto:{event.sender}",
    )
    return {
        "accepted": True,
        "triage": asdict(triage),
        "routing": asdict(routing),
        "sheet_row": to_sheet_row(tender),
    }


_CHUNK_BYTES = 64 * 1024


@app.post("/webhook/process-digest", dependencies=[Depends(verify_webhook_secret)])
def process_digest_webhook(
    file: Annotated[UploadFile, File(...)],
) -> dict[str, Any]:
    """Parse an uploaded .xlsx tender digest and return flat Google Sheets rows."""
    filename = file.filename or ""
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .xlsx files are supported.",
        )

    tmp_path: Path | None = None
    try:
        total_bytes = 0
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            while True:
                chunk = file.file.read(_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > _MAX_DIGEST_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="Uploaded file exceeds 10 MB limit.",
                    )
                tmp.write(chunk)
        tenders = parse_excel_digest(tmp_path, REGIONS_MAP, TEAM_ROSTER)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink()

    rows = [to_sheet_row(t) for t in tenders]
    return {"accepted_count": len(rows), "rows": rows}
