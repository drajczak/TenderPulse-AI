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
from unidecode import unidecode

from src.cpv_filter import detect_cpv_flags, find_exclusion_reason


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
    estimated_budget_amount: int | None
    estimated_budget_currency: str | None
    estimated_budget_eur: int | None
    cpv_guess: str
    win_probability_score: int
    risk_flags: tuple[str, ...]
    recommended_action: str
    ai_mode: str  # "gemini" | "mock-heuristic"


VOIVODESHIPS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("Dolnośląskie", ("dolnoslask", "wroclaw"), "Wrocław"),
    ("Kujawsko-Pomorskie", ("kujawsko-pomorsk", "kujawsko pomorsk", "bydgoszcz", "torun"), "Bydgoszcz"),
    ("Lubelskie", ("lubelsk", "lublin"), "Lublin"),
    ("Lubuskie", ("lubusk", "zielona gora", "gorzow"), "Zielona Góra"),
    ("Łódzkie", ("lodzk", "lodz"), "Łódź"),
    ("Małopolskie", ("malopolsk", "krakow", "tarnow"), "Kraków"),
    ("Mazowieckie", ("mazowieck", "warszaw", "radom"), "Warszawa"),
    ("Opolskie", ("opolsk", "opole"), "Opole"),
    ("Podkarpackie", ("podkarpack", "rzeszow"), "Rzeszów"),
    ("Podlaskie", ("podlask", "bialystok"), "Białystok"),
    ("Pomorskie", ("pomorsk", "gdansk", "gdynia"), "Gdańsk"),
    ("Śląskie", ("slask", "katowic", "gliwic"), "Katowice"),
    ("Świętokrzyskie", ("swietokrzysk", "kielce"), "Kielce"),
    ("Warmińsko-Mazurskie", ("warminsko-mazursk", "warminsko mazursk", "olsztyn"), "Olsztyn"),
    ("Wielkopolskie", ("wielkopolsk", "poznan"), "Poznań"),
    ("Zachodniopomorskie", ("zachodniopomorsk", "szczecin"), "Szczecin"),
)

_REGION_PATTERNS: tuple[tuple[re.Pattern[str], str, str], ...] = tuple(
    (re.compile(rf"\b{re.escape(token)}\w*\b"), canonical, default_city)
    for token, canonical, default_city in sorted(
        (
            (token, canonical, default_city)
            for canonical, tokens, default_city in VOIVODESHIPS
            for token in tokens
        ),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)


def _extract_county(text: str, canonical_woj: str, default_city: str) -> str:
    norm = unidecode(text).lower()
    if canonical_woj == "Śląskie" and "gliwic" in norm:
        return "Gliwice"
    match = re.search(r"\bpow(?:iat|iecie|\.)\s+([a-z0-9-]+)", norm)
    if match:
        raw_county = match.group(1)
        if raw_county.startswith("gliwic"):
            return "Gliwice"
        return raw_county.capitalize()
    return default_city


def _extract_region(text: str) -> tuple[str, str]:
    norm = unidecode(text).lower()
    for pattern, canonical, default_city in _REGION_PATTERNS:
        if pattern.search(norm):
            county = _extract_county(text, canonical, default_city)
            return canonical, county
    return "", ""


_DEADLINE_CUE_RE = re.compile(
    r"(?:termin\s+skladania(?:\s+ofert)?|termin\s*:|do\s+dnia|nie\s+pozniej\s+niz|oferty\s+nalezy\s+zlozyc)"
)
_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2}|\d{2}[.-]\d{2}[.-]20\d{2})\b")
_BUDGET_RE = re.compile(
    r"(\d[\d .\u00a0]*(?:,\d+)?)"
    r"(?:[ \u00a0]+(mln|tys\.?))?"
    r"[ \u00a0]*(eur|pln|zl)"
    r"(?:[ \u00a0]+(?:netto|brutto))?",
    re.IGNORECASE,
)


def _normalize_date(raw_date: str) -> str:
    if re.match(r"^20\d{2}-\d{2}-\d{2}$", raw_date):
        return raw_date
    sep = "." if "." in raw_date else "-"
    day, month, year = raw_date.split(sep)
    return f"{year}-{month}-{day}"


def _extract_deadline(text: str) -> str:
    norm = unidecode(text).lower()
    for cue in _DEADLINE_CUE_RE.finditer(norm):
        window = norm[cue.end() : cue.end() + 60]
        match = _DATE_RE.search(window)
        if match:
            return _normalize_date(match.group(1))
    first_match = _DATE_RE.search(norm)
    return _normalize_date(first_match.group(1)) if first_match else ""


def _extract_budget(text: str) -> tuple[int | None, str | None]:
    norm = unidecode(text).lower()
    match = _BUDGET_RE.search(norm)
    if not match:
        return None, None
    raw_num, scale, raw_curr = match.groups()
    cleaned_num = raw_num.replace(" ", "").replace("\u00a0", "")
    if scale:
        value = float(cleaned_num.replace(",", "."))
        multiplier = 1_000_000 if scale.startswith("mln") else 1_000
        amount = int(round(value * multiplier))
    else:
        if "," in cleaned_num and "." in cleaned_num:
            cleaned_num = cleaned_num.replace(".", "").split(",")[0]
        elif "," in cleaned_num:
            cleaned_num = cleaned_num.split(",")[0]
        elif "." in cleaned_num:
            parts = cleaned_num.split(".")
            if all(len(p) == 3 for p in parts[1:]):
                cleaned_num = "".join(parts)
            else:
                cleaned_num = parts[0]
        amount = int(cleaned_num)

    currency = "EUR" if raw_curr == "eur" else "PLN"
    return amount, currency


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
            estimated_budget_amount=None,
            estimated_budget_currency=None,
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
            estimated_budget_amount=None,
            estimated_budget_currency=None,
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

    deadline = _extract_deadline(f"{subject}\n{body}")
    budget_amount, budget_currency = _extract_budget(f"{subject}\n{body}")
    budget_eur = budget_amount if budget_currency == "EUR" else None

    flags: list[str] = []
    if not deadline:
        flags.append("DEADLINE_UNKNOWN")
    if "piln" in full_text or "krótki termin" in full_text:
        flags.append("SHORT_DEADLINE")
    elif deadline:
        try:
            ref_date = datetime.fromisoformat(str(email_payload.get("received_at", "2026-12-13")).replace("Z", "+00:00")).date()
            dl_date = datetime.strptime(deadline, "%Y-%m-%d").date()
            if (dl_date - ref_date).days <= 5:
                flags.append("SHORT_DEADLINE")
        except ValueError:
            pass

    if find_exclusion_reason(f"{subject}\n{body}") is not None:
        flags.append("EXCLUDED_TYPE")
        score = max(10, score - 50)

    for flag in detect_cpv_flags(f"{subject}\n{body}"):
        if flag not in flags:
            flags.append(flag)

    if not woj:
        flags.append("REGION_UNKNOWN")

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
        estimated_budget_amount=budget_amount,
        estimated_budget_currency=budget_currency,
        estimated_budget_eur=budget_eur,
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
        "estimated_budget_amount (int or null), estimated_budget_currency (PLN | EUR | null), "
        "cpv_guess (str), "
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
        parsed_amount = parsed.get("estimated_budget_amount")
        parsed_currency = parsed.get("estimated_budget_currency")
        parsed_eur = parsed_amount if parsed_currency == "EUR" else parsed.get("estimated_budget_eur")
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
            estimated_budget_amount=parsed_amount,
            estimated_budget_currency=parsed_currency,
            estimated_budget_eur=parsed_eur,
            cpv_guess=str(parsed.get("cpv_guess", "")),
            win_probability_score=int(parsed.get("win_probability_score", 0)),
            risk_flags=tuple(parsed.get("risk_flags", [])),
            recommended_action=str(parsed.get("recommended_action", "")),
            ai_mode="gemini",
        )
    except Exception:
        # Graceful fallback so transient API errors never break ingestion
        return _heuristic_triage(email_payload)
