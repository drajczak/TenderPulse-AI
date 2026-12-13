"""Tests for AI triage, region/budget/deadline extraction, and Gemini integration."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests as req_lib

from src.ai_triage import analyze_email


def test_ai_triage_mock_fallback_and_noise_rejection() -> None:
    rfp = {
        "message_id": "m1",
        "from": "zakupy@kruszywa-poludnie.example",
        "subject": "PILNE Zapytanie ofertowe: Mobilna kruszarka szczękowa",
        "body": "Woj. śląskie, powiat gliwicki. Termin: 2026-12-16. Budżet: 420 000 EUR.",
        "received_at": "2026-12-13T09:00:00Z",
    }
    res = analyze_email(rfp, force_mock=True)
    assert res.is_relevant is True
    assert res.classification == "DIRECT_RFP_INVITATION"
    assert res.equipment_category == "kruszarki_przesiewacze"
    assert "SHORT_DEADLINE" in res.risk_flags

    noise = {
        "message_id": "m2",
        "from": "news@spam.example",
        "subject": "Webinar logistyka",
        "body": "Zapraszamy na webinar o wózkach widłowych.",
    }
    noise_res = analyze_email(noise, force_mock=True)
    assert noise_res.is_relevant is False
    assert noise_res.classification == "IRRELEVANT"


@pytest.mark.parametrize(
    ("text_snippet", "expected_woj", "expected_county", "expect_unknown"),
    [
        ("Realizacja: woj. dolnośląskie.", "Dolnośląskie", "Wrocław", False),
        ("Miejsce: województwo śląskie, powiat gliwicki.", "Śląskie", "Gliwice", False),
        ("Lokalizacja: zachodniopomorskie.", "Zachodniopomorskie", "Szczecin", False),
        ("Dostawa na terenie pomorskiego.", "Pomorskie", "Gdańsk", False),
        ("Projekt realizowany w kujawsko-pomorskim.", "Kujawsko-Pomorskie", "Bydgoszcz", False),
        ("Obszar: warmińsko-mazurskie.", "Warmińsko-Mazurskie", "Olsztyn", False),
        ("Dostawa w mazowieckiem, pow. radom.", "Mazowieckie", "Radom", False),
        ("Tarnowskie Góry, woj. śląskie.", "Śląskie", "Katowice", False),
        ("Radomsko, woj. łódzkie.", "Łódzkie", "Łódź", False),
        ("Dostawa do Tarnowa.", "Małopolskie", "Kraków", False),
        ("Dostawa koparki bez wskazanej lokalizacji.", "", "", True),
    ],
)
def test_region_extraction_all_voivodeships_and_unknown(
    text_snippet: str,
    expected_woj: str,
    expected_county: str,
    expect_unknown: bool,
) -> None:
    res = analyze_email(
        {
            "message_id": "reg-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 20t",
            "body": f"{text_snippet} Termin: 2026-12-28.",
            "received_at": "2026-12-13T09:00:00Z",
        },
        force_mock=True,
    )
    assert res.voivodeship == expected_woj
    assert res.county == expected_county
    if expect_unknown:
        assert "REGION_UNKNOWN" in res.risk_flags
    else:
        assert "REGION_UNKNOWN" not in res.risk_flags


def test_missing_deadline_sets_deadline_unknown() -> None:
    res = analyze_email(
        {
            "message_id": "no-date",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 20t",
            "body": "Dostawa w woj. mazowieckim.",
        },
        force_mock=True,
    )
    assert res.submission_deadline == ""
    assert "DEADLINE_UNKNOWN" in res.risk_flags


@pytest.mark.parametrize(
    ("budget_text", "expected_amount", "expected_currency", "expected_eur"),
    [
        ("Budżet: 420 000 EUR netto.", 420000, "EUR", 420000),
        ("Wartość szacunkowa: 420.000,00 zł brutto.", 420000, "PLN", None),
        ("Budżet: 1 250 000 PLN.", 1250000, "PLN", None),
        ("Szacowany koszt: 1,2 mln zł netto.", 1200000, "PLN", None),
        ("Kwota: 850 tys. zł.", 850000, "PLN", None),
    ],
)
def test_budget_extraction_pln_and_eur(
    budget_text: str,
    expected_amount: int,
    expected_currency: str,
    expected_eur: int | None,
) -> None:
    res = analyze_email(
        {
            "message_id": "b-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 22t",
            "body": f"Woj. mazowieckie. {budget_text} Termin: 2026-12-28.",
            "received_at": "2026-12-13T09:00:00Z",
        },
        force_mock=True,
    )
    assert res.estimated_budget_amount == expected_amount
    assert res.estimated_budget_currency == expected_currency
    assert res.estimated_budget_eur == expected_eur


def test_deadline_prefers_cue_window_over_publication_date() -> None:
    res = analyze_email(
        {
            "message_id": "d-1",
            "from": "buyer@example.com",
            "subject": "Przetarg na koparkę",
            "body": "Ogłoszono dnia 01.12.2026 w woj. małopolskim. Termin składania ofert: 22.12.2026.",
            "received_at": "2026-12-13T09:00:00Z",
        },
        force_mock=True,
    )
    assert res.submission_deadline == "2026-12-22"


def test_gemini_integration_validation_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "secret-gemini-key")
    email = {
        "message_id": "gem-1",
        "from": "buyer@example.com",
        "subject": "Zapytanie ofertowe: spycharka gąsienicowa",
        "body": "Dostawa w woj. mazowieckim. Termin: 2026-12-15.",
        "received_at": "2026-12-13T09:00:00Z",
    }

    captured_urls: list[str] = []
    captured_headers: list[dict[str, str]] = []

    class FakeResp:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(self._payload)}]}}
                ]
            }

    def fake_ok(url: str, headers: dict[str, str], **kwargs: Any) -> FakeResp:
        captured_urls.append(url)
        captured_headers.append(headers)
        return FakeResp(
            {
                "classification": "DIRECT_RFP_INVITATION",
                "is_relevant": True,
                "buyer_name": "Buyer Sp. z o.o.",
                "title": "Zapytanie ofertowe: spycharka gąsienicowa",
                "equipment_category": "maszyny_ziemne",
                "voivodeship": "Mazowieckie",
                "county": "Warszawa",
                "submission_deadline": "2026-12-15",
                "estimated_budget_amount": 500000,
                "estimated_budget_currency": "PLN",
                "cpv_guess": "43210000-8",
                "win_probability_score": 82,
                "risk_flags": "CUSTOM_FLAG",
                "recommended_action": "Quote",
            }
        )

    monkeypatch.setattr("src.ai_triage.requests.post", fake_ok)
    ok_res = analyze_email(email, force_mock=False)
    assert ok_res.ai_mode == "gemini"
    assert ok_res.equipment_category == "maszyny_ziemne"
    assert "CUSTOM_FLAG" in ok_res.risk_flags
    assert "SHORT_DEADLINE" in ok_res.risk_flags
    assert "secret-gemini-key" not in captured_urls[0]
    assert captured_headers[0]["x-goog-api-key"] == "secret-gemini-key"

    def fake_bad_category(url: str, headers: dict[str, str], **kwargs: Any) -> FakeResp:
        return FakeResp(
            {
                "classification": "DIRECT_RFP_INVITATION",
                "is_relevant": True,
                "equipment_category": "invalid_cat",
                "win_probability_score": 50,
            }
        )

    monkeypatch.setattr("src.ai_triage.requests.post", fake_bad_category)
    bad_cat_res = analyze_email(email, force_mock=False)
    assert bad_cat_res.ai_mode == "heuristic-fallback"

    def fake_timeout(*args: Any, **kwargs: Any) -> FakeResp:
        raise req_lib.Timeout("timed out")

    monkeypatch.setattr("src.ai_triage.requests.post", fake_timeout)
    timeout_res = analyze_email(email, force_mock=False)
    assert timeout_res.ai_mode == "heuristic-fallback"


def test_wozidla_category_and_cpv() -> None:
    res = analyze_email(
        {
            "message_id": "woz-1",
            "from": "kopalnia@example.com",
            "subject": "Zapytanie ofertowe: wozidło technologiczne 30t",
            "body": "Dostawa w woj. dolnośląskim. Termin: 2026-12-28.",
            "received_at": "2026-12-13T09:00:00Z",
        },
        force_mock=True,
    )
    assert res.is_relevant is True
    assert res.equipment_category == "wozidla"
    assert res.cpv_guess.startswith("34142000")


def test_heuristic_triage_exclusions_and_warranty_mock() -> None:
    excluded = analyze_email(
        {
            "message_id": "excl-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: wynajem ładowarki kołowej",
            "body": "Wynajem na 3 miesiące w woj. mazowieckim. Termin: 2026-12-28.",
            "received_at": "2026-12-13T09:00:00Z",
        },
        force_mock=True,
    )
    assert excluded.is_relevant is False
    assert "EXCLUDED_TYPE" in excluded.risk_flags
    assert "wynajem" in excluded.recommended_action.lower()

    warranty_rfp = analyze_email(
        {
            "message_id": "msg-rfp-2026-001",
            "from": "przetargi@infra-budowa.example",
            "subject": "Zaproszenie do złożenia oferty: Dostawa koparki gąsienicowej 25t",
            "body": (
                "Miejsce realizacji: Kraków, woj. małopolskie. "
                "Prosimy o informacje o warunkach gwarancji serwisowej. Termin: 2026-12-22."
            ),
            "received_at": "2026-12-13T09:00:00Z",
        },
        force_mock=True,
    )
    assert warranty_rfp.is_relevant is True
    assert "EXCLUDED_TYPE" not in warranty_rfp.risk_flags


@pytest.mark.parametrize(
    "received_at",
    [
        "2026-12-13T09:00:00Z",
        "2026-12-13T09:00:00+02:00",
        "2026-12-13",
        "Sun, 13 Dec 2026 09:00:00 +0100",
    ],
)
def test_received_at_formats_trigger_short_deadline(received_at: str) -> None:
    res = analyze_email(
        {
            "message_id": "rec-fmt-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 22t",
            "body": "Dostawa w woj. mazowieckim. Termin składania ofert: 2026-12-15.",
            "received_at": received_at,
        },
        force_mock=True,
    )
    assert "SHORT_DEADLINE" in res.risk_flags


def test_past_and_invalid_deadlines() -> None:
    past = analyze_email(
        {
            "message_id": "past-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 22t",
            "body": "Ogłoszono 01.12.2026. Dostawa w woj. mazowieckim.",
            "received_at": "2026-12-13",
        },
        force_mock=True,
    )
    assert past.submission_deadline == ""
    assert "DEADLINE_UNKNOWN" in past.risk_flags
    assert "SHORT_DEADLINE" not in past.risk_flags

    invalid = analyze_email(
        {
            "message_id": "inv-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 22t",
            "body": "Dostawa w woj. mazowieckim. Termin: 32.13.2026.",
            "received_at": "2026-12-13",
        },
        force_mock=True,
    )
    assert invalid.submission_deadline == ""
    assert "DEADLINE_UNKNOWN" in invalid.risk_flags
