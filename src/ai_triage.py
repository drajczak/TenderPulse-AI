"""AI Triage & Extraction engine for unstructured RFP/RFQ invitation emails.

Supports Gemini API when GEMINI_API_KEY is configured, and falls back to a
deterministic offline heuristic analyzer in --mock / no-key mode.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests


@dataclass(frozen=True)
class EmailTriageResult:
    """Structured AI classification & extraction output for an incoming email."""

    message_id: str
    classification: str  # DIRECT_RFP_INVITATION | TENDER_DIGEST_XLS | IRRELEVANT
    is_relevant: bool
    buyer_name: str
    title: str
    equipment_category: str
    voivodeship: str
    county: str
    submission_deadline: str
    estimated_budget_eur: int | None
    cpv_guess: str
    win_probability_score: int
    risk_flags: tuple[str, ...]
    recommended_action: str
    ai_mode: str  # "gemini" | "mock-heuristic"


def _extract_region(text: str) -> tuple[str, str]:
    lower = text.lower()
    region_rules = (
        ("małopolsk", "Małopolskie", "Kraków"),
        ("śląsk", "Śląskie", "Gliwice" if "gliwic" in lower else "Katowice"),
        ("mazowieck", "Mazowieckie", "Warszawa"),
        ("wielkopolsk", "Wielkopolskie", "Poznań"),
        ("dolnośląsk", "Dolnośląskie", "Wrocław"),
        ("pomorsk", "Pomorskie", "Gdańsk"),
    )
    for token, woj, county in region_rules:
        if token in lower:
            return woj, county
    return "Mazowieckie", "Warszawa"


def _heuristic_triage(email_payload: dict[str, Any]) -> EmailTriageResult:
    msg_id = str(email_payload.get("message_id", "msg-unknown"))
    subject = str(email_payload.get("subject", ""))
    body = str(email_payload.get("body", ""))
    sender = str(email_payload.get("from", ""))
    full_text = f"{subject}\n{body}".lower()

    if email_payload.get("has_attachments") and "raport" in full_text:
        return EmailTriageResult(
            message_id=msg_id,
            classification="TENDER_DIGEST_XLS",
            is_relevant=True,
            buyer_name="Tender Aggregator Digest",
            title=subject,
            equipment_category="mixed",
            voivodeship="",
            county="",
            submission_deadline="",
            estimated_budget_eur=None,
            cpv_guess="43200000-5",
            win_probability_score=70,
            risk_flags=(),
            recommended_action="Parse Excel attachment via CPV pipeline",
            ai_mode="mock-heuristic",
        )

    rfp_signals = ("zaproszenie", "zapytanie ofertowe", "rfp", "rfq", "ofertę", "przetarg")
    machinery_signals = ("kopark", "ładowark", "ladowark", "kruszark", "przesiewacz", "wozidł")
    if not (any(s in full_text for s in rfp_signals) and any(m in full_text for m in machinery_signals)):
        return EmailTriageResult(
            message_id=msg_id,
            classification="IRRELEVANT",
            is_relevant=False,
            buyer_name=sender,
            title=subject,
            equipment_category="none",
            voivodeship="",
            county="",
            submission_deadline="",
            estimated_budget_eur=None,
            cpv_guess="",
            win_probability_score=0,
            risk_flags=("OUT_OF_SCOPE",),
            recommended_action="Archive / ignore",
            ai_mode="mock-heuristic",
        )

    if "kruszark" in full_text or "przesiewacz" in full_text:
        category, cpv = "kruszarki_przesiewacze", "43410000-8"
        score = 84
    elif "ładowark" in full_text or "ladowark" in full_text:
        category, cpv = "ladowarki", "43250000-0"
        score = 78
    else:
        category, cpv = "koparki", "43261000-0"
        score = 81

    woj, county = _extract_region(full_text)

    deadline_match = re.search(r"(202\d-\d{2}-\d{2})", full_text)
    deadline = deadline_match.group(1) if deadline_match else "2026-12-30"

    budget_match = re.search(r"(\d[\d\s]{2,})\s*eur", full_text)
    budget = int(re.sub(r"\s+", "", budget_match.group(1))) if budget_match else None

    flags: list[str] = []
    if "piln" in full_text or "krótki termin" in full_text:
        flags.append("SHORT_DEADLINE")
    else:
        try:
            ref_date = datetime.fromisoformat(str(email_payload.get("received_at", "2026-12-13")).replace("Z", "+00:00")).date()
            dl_date = datetime.strptime(deadline, "%Y-%m-%d").date()
            if (dl_date - ref_date).days <= 5:
                flags.append("SHORT_DEADLINE")
        except ValueError:
            pass

    if "używan" in full_text or "wynajem" in full_text:
        flags.append("EXCLUDED_TYPE")
        score = max(10, score - 50)

    buyer = sender.split("@")[-1].split(".")[0].replace("-", " ").title() if "@" in sender else "Unknown Buyer"

    return EmailTriageResult(
        message_id=msg_id,
        classification="DIRECT_RFP_INVITATION",
        is_relevant=True,
        buyer_name=buyer,
        title=subject,
        equipment_category=category,
        voivodeship=woj,
        county=county,
        submission_deadline=deadline,
        estimated_budget_eur=budget,
        cpv_guess=cpv,
        win_probability_score=score,
        risk_flags=tuple(flags),
        recommended_action="Append to Google Sheet & notify assigned PH/WS immediately",
        ai_mode="mock-heuristic",
    )


def analyze_email(email_payload: dict[str, Any], force_mock: bool = False) -> EmailTriageResult:
    """Classify and extract structured tender data from an incoming email."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if force_mock or not api_key:
        return _heuristic_triage(email_payload)

    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    prompt = (
        "You are an AI tender qualification assistant for a heavy construction machinery dealer. "
        "Classify the email and return ONLY valid JSON with keys: "
        "classification (DIRECT_RFP_INVITATION | TENDER_DIGEST_XLS | IRRELEVANT), "
        "is_relevant (bool), buyer_name (str), title (str), equipment_category "
        "(koparki | ladowarki | kruszarki_przesiewacze | wozidla | none), "
        "voivodeship (str), county (str), submission_deadline (YYYY-MM-DD), "
        "estimated_budget_eur (int or null), cpv_guess (str), "
        "win_probability_score (0-100 int), risk_flags (list[str]), recommended_action (str).\n\n"
        f"Subject: {email_payload.get('subject', '')}\n"
        f"From: {email_payload.get('from', '')}\n"
        f"Body:\n{email_payload.get('body', '')}"
    )

    try:
        resp = requests.post(
            endpoint,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=20,
        )
        resp.raise_for_status()
        raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        return EmailTriageResult(
            message_id=str(email_payload.get("message_id", "msg-unknown")),
            classification=parsed.get("classification", "IRRELEVANT"),
            is_relevant=bool(parsed.get("is_relevant", False)),
            buyer_name=str(parsed.get("buyer_name", "")),
            title=str(parsed.get("title", email_payload.get("subject", ""))),
            equipment_category=str(parsed.get("equipment_category", "none")),
            voivodeship=str(parsed.get("voivodeship", "")),
            county=str(parsed.get("county", "")),
            submission_deadline=str(parsed.get("submission_deadline", "")),
            estimated_budget_eur=parsed.get("estimated_budget_eur"),
            cpv_guess=str(parsed.get("cpv_guess", "")),
            win_probability_score=int(parsed.get("win_probability_score", 0)),
            risk_flags=tuple(parsed.get("risk_flags", [])),
            recommended_action=str(parsed.get("recommended_action", "")),
            ai_mode="gemini",
        )
    except Exception:
        # Graceful fallback so transient API errors never break ingestion
        return _heuristic_triage(email_payload)
