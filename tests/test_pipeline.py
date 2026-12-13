"""Unit and integration tests for TenderPulse AI."""

from pathlib import Path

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


def test_demo_pipeline_and_webhook():
    summary = run_demo_pipeline(PROJECT_ROOT, force_mock=True)
    assert summary["excel_accepted"] == 3
    assert summary["ai_rfp_accepted"] == 2
    assert summary["total_unique"] == 5
    assert Path(summary["json_export"]).exists()
    assert Path(summary["csv_export"]).exists()

    client = TestClient(app)
    resp = client.post(
        "/webhook/process-email",
        json={
            "message_id": "wh-001",
            "from": "przetargi@infra-budowa.example",
            "subject": "Zaproszenie do złożenia oferty: koparka 22t",
            "body": "Realizacja: Warszawa, woj. mazowieckie. Termin 2026-12-28.",
            "force_mock": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] is True
    assert body["sheet_row"]["PH"] == "JK"
