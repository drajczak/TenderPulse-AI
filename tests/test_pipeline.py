"""Unit and integration tests for TenderPulse AI."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.ai_triage import analyze_email
from src.cpv_filter import evaluate_tender_row
from src.pipeline import deduplicate_tenders, run_demo_pipeline
from src.territorial_mapper import load_json, map_territory
from src.webhook_server import app

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_cpv_filter_accepts_excavator_and_excludes_rental():
    ok = evaluate_tender_row("Dostawa koparki gąsienicowej 25t", ["43261000-0"])
    assert ok.accepted is True
    assert ok.category == "koparki"

    rental = evaluate_tender_row("Wynajem ładowarki kołowej", ["43250000-0"])
    assert rental.accepted is False
    assert "wynajem" in rental.reason.lower()

    warranty = evaluate_tender_row(
        "Dostawa koparki gąsienicowej wraz z serwisem gwarancyjnym",
        ["43261000-0"],
    )
    assert warranty.accepted is True
    assert warranty.category == "koparki"

    service_only = evaluate_tender_row("Usługa serwisowa ładowarek", ["43250000-0"])
    assert service_only.accepted is False

    leasing = evaluate_tender_row("Dostawa ładowarki w formie leasingu", ["43250000-0"])
    assert leasing.accepted is True
    assert "LEASING" in leasing.flags

    tires = evaluate_tender_row("Dostawa opon do wozideł", ["34142000-0"])
    assert tires.accepted is False


def test_territorial_routing_mining_specialist_override():
    regions = load_json(PROJECT_ROOT / "data" / "mock_regions.json")
    team = load_json(PROJECT_ROOT / "data" / "mock_team.json")

    normal = map_territory("Małopolskie", "Kraków", "koparki", regions, team)
    assert normal.ph_code == "MW"
    assert normal.ws_code == "KT"

    mining = map_territory("Małopolskie", "Kraków", "kruszarki_przesiewacze", regions, team)
    assert mining.ph_code == "MINING_SPEC"
    assert "marek.wisniewski@nordic-heavy.example" in mining.cc_emails


def test_ai_triage_mock_fallback_and_noise_rejection():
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


def test_demo_pipeline_and_webhook(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", "test-secret-123")
    monkeypatch.setenv("TENDERPULSE_FORCE_MOCK", "1")
    summary = run_demo_pipeline(PROJECT_ROOT, force_mock=True)
    assert summary["excel_accepted"] == 3
    assert summary["ai_rfp_accepted"] == 2
    assert summary["total_unique"] == 5
    assert Path(summary["json_export"]).exists()
    assert Path(summary["csv_export"]).exists()

    client = TestClient(app)
    resp = client.post(
        "/webhook/process-email",
        headers={"X-TenderPulse-Secret": "test-secret-123"},
        json={
            "message_id": "wh-001",
            "from": "przetargi@infra-budowa.example",
            "subject": "Zaproszenie do złożenia oferty: koparka 22t",
            "body": "Realizacja: Warszawa, woj. mazowieckie. Termin 2026-12-28.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] is True
    assert body["sheet_row"]["PH"] == "JK"


def test_webhook_auth_and_force_mock_ignored(monkeypatch: pytest.MonkeyPatch):
    client = TestClient(app)
    payload = {
        "message_id": "wh-auth",
        "from": "przetargi@infra-budowa.example",
        "subject": "Zaproszenie do złożenia oferty: koparka 22t",
        "body": "Realizacja: Warszawa, woj. mazowieckie. Termin 2026-12-28.",
    }

    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", "change-me-in-production")
    monkeypatch.delenv("TENDERPULSE_ALLOW_INSECURE", raising=False)
    assert client.post("/webhook/process-email", json=payload).status_code == 503

    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", "super-secret")
    assert client.post("/webhook/process-email", json=payload).status_code == 401
    assert (
        client.post(
            "/webhook/process-email",
            headers={"X-TenderPulse-Secret": "wrong"},
            json=payload,
        ).status_code
        == 401
    )

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.delenv("TENDERPULSE_FORCE_MOCK", raising=False)
    called_gemini = False

    def fake_post(*args, **kwargs):
        import requests as req_lib

        nonlocal called_gemini
        called_gemini = True
        raise req_lib.RequestException("network blocked in test")

    monkeypatch.setattr("src.ai_triage.requests.post", fake_post)
    ok = client.post(
        "/webhook/process-email",
        headers={"X-TenderPulse-Secret": "super-secret"},
        json={**payload, "force_mock": True},
    )
    assert ok.status_code == 200
    assert called_gemini is True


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
        ("Dostawa koparki bez wskazanej lokalizacji.", "", "", True),
    ],
)
def test_region_extraction_all_voivodeships_and_unknown(
    text_snippet: str,
    expected_woj: str,
    expected_county: str,
    expect_unknown: bool,
):
    res = analyze_email(
        {
            "message_id": "reg-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 20t",
            "body": f"{text_snippet} Termin: 2026-12-28.",
        },
        force_mock=True,
    )
    assert res.voivodeship == expected_woj
    assert res.county == expected_county
    if expect_unknown:
        assert "REGION_UNKNOWN" in res.risk_flags
    else:
        assert "REGION_UNKNOWN" not in res.risk_flags


def test_unknown_region_routes_to_unassigned_and_missing_deadline_flagged():
    regions = load_json(PROJECT_ROOT / "data" / "mock_regions.json")
    team = load_json(PROJECT_ROOT / "data" / "mock_team.json")

    fallback = map_territory("Podlaskie", "Białystok", "koparki", regions, team)
    assert fallback.is_fallback is True
    assert fallback.ph_code == "UNASSIGNED"
    assert fallback.ws_code == "UNASSIGNED"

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


def test_digest_email_and_process_digest_endpoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", "digest-secret")
    monkeypatch.setenv("TENDERPULSE_FORCE_MOCK", "1")
    client = TestClient(app)

    digest_mail = client.post(
        "/webhook/process-email",
        headers={"X-TenderPulse-Secret": "digest-secret"},
        json={
            "message_id": "dig-1",
            "from": "digest@aggregator.example",
            "subject": "Dzienny raport przetargów",
            "body": "W załączniku raport przetargowy.",
            "has_attachments": True,
        },
    )
    assert digest_mail.status_code == 200
    assert digest_mail.json()["accepted"] is False
    assert digest_mail.json()["next_step"] == "POST attachment to /webhook/process-digest"

    from src.mock_generator import create_mock_excel_report

    xlsx_path = create_mock_excel_report(tmp_path / "digest.xlsx")
    with xlsx_path.open("rb") as handle:
        resp = client.post(
            "/webhook/process-digest",
            headers={"X-TenderPulse-Secret": "digest-secret"},
            files={"file": ("digest.xlsx", handle, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["accepted_count"] == 3
    assert len(data["rows"]) == 3
    assert "ID" in data["rows"][0]

    bad = client.post(
        "/webhook/process-digest",
        headers={"X-TenderPulse-Secret": "digest-secret"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 400


def test_cross_source_deduplication_and_merge():
    from src.pipeline import ProcessedTender

    excel_item = ProcessedTender(
        tender_id="TP-2026-999",
        source="excel_digest",
        title="Dostawa koparki gąsienicowej 25t",
        category="koparki",
        cpv="43261000-0",
        voivodeship="Mazowieckie",
        county="Warszawa",
        deadline="2026-12-28",
        ph_code="JK",
        ph_email="jan.kowalski@nordic-heavy.example",
        ws_code="AN",
        cc_emails=["anna.nowak@nordic-heavy.example"],
        win_score=None,
        risk_flags=["LEASING"],
        link="https://tenders.example/999",
    )
    email_dup = ProcessedTender(
        tender_id="msg-rfp-999",
        source="direct_rfp_ai (gemini)",
        title="Zaproszenie do złożenia oferty: koparki gąsienicowej 25t",
        category="koparki",
        cpv="43261000-0",
        voivodeship="Mazowieckie",
        county="Warszawa",
        deadline="2026-12-28",
        ph_code="JK",
        ph_email="jan.kowalski@nordic-heavy.example",
        ws_code="AN",
        cc_emails=["anna.nowak@nordic-heavy.example"],
        win_score=88,
        risk_flags=["SHORT_DEADLINE"],
        link="mailto:buyer@example.com",
    )
    different_deadline = ProcessedTender(
        tender_id="msg-rfp-1000",
        source="direct_rfp_ai (gemini)",
        title="Zaproszenie do złożenia oferty: koparki gąsienicowej 25t",
        category="koparki",
        cpv="43261000-0",
        voivodeship="Mazowieckie",
        county="Warszawa",
        deadline="2027-01-15",
        ph_code="JK",
        ph_email="jan.kowalski@nordic-heavy.example",
        ws_code="AN",
        cc_emails=[],
        win_score=75,
        risk_flags=[],
        link="mailto:buyer2@example.com",
    )

    merged = deduplicate_tenders([excel_item, email_dup])
    assert len(merged) == 1
    assert merged[0].win_score == 88
    assert merged[0].source == "excel_digest+direct_rfp_ai (gemini)"
    assert set(merged[0].risk_flags) == {"LEASING", "SHORT_DEADLINE"}

    distinct = deduplicate_tenders([excel_item, different_deadline])
    assert len(distinct) == 2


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
):
    res = analyze_email(
        {
            "message_id": "b-1",
            "from": "buyer@example.com",
            "subject": "Zapytanie ofertowe: koparka 22t",
            "body": f"Woj. mazowieckie. {budget_text} Termin: 2026-12-28.",
        },
        force_mock=True,
    )
    assert res.estimated_budget_amount == expected_amount
    assert res.estimated_budget_currency == expected_currency
    assert res.estimated_budget_eur == expected_eur


def test_deadline_prefers_cue_window_over_publication_date():
    res = analyze_email(
        {
            "message_id": "d-1",
            "from": "buyer@example.com",
            "subject": "Przetarg na koparkę",
            "body": "Ogłoszono dnia 01.12.2026 w woj. małopolskim. Termin składania ofert: 22.12.2026.",
        },
        force_mock=True,
    )
    assert res.submission_deadline == "2026-12-22"


def test_gemini_integration_validation_and_fallback(monkeypatch: pytest.MonkeyPatch):
    import json
    import requests as req_lib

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
        def __init__(self, payload: dict):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(self._payload)}]}}
                ]
            }

    def fake_ok(url: str, headers: dict, **kwargs):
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
                "risk_flags": [],
                "recommended_action": "Quote",
            }
        )

    monkeypatch.setattr("src.ai_triage.requests.post", fake_ok)
    ok_res = analyze_email(email, force_mock=False)
    assert ok_res.ai_mode == "gemini"
    assert ok_res.equipment_category == "maszyny_ziemne"
    assert "SHORT_DEADLINE" in ok_res.risk_flags
    assert "secret-gemini-key" not in captured_urls[0]
    assert captured_headers[0]["x-goog-api-key"] == "secret-gemini-key"

    def fake_bad_category(url: str, headers: dict, **kwargs):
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

    def fake_timeout(*args, **kwargs):
        raise req_lib.Timeout("timed out")

    monkeypatch.setattr("src.ai_triage.requests.post", fake_timeout)
    timeout_res = analyze_email(email, force_mock=False)
    assert timeout_res.ai_mode == "heuristic-fallback"
