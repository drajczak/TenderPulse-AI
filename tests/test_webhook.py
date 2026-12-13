"""Tests for FastAPI webhook security and endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
import requests as req_lib
from fastapi.testclient import TestClient

from src.mock_generator import create_mock_excel_report
from src.webhook_server import app


def test_webhook_auth_and_force_mock_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)
    payload = {
        "message_id": "wh-auth",
        "from": "przetargi@infra-budowa.example",
        "subject": "Zaproszenie do złożenia oferty: koparka 22t",
        "body": "Realizacja: Warszawa, woj. mazowieckie. Termin 2026-12-28.",
        "received_at": "2026-12-13T09:00:00Z",
    }

    monkeypatch.delenv("TENDERPULSE_WEBHOOK_SECRET", raising=False)
    assert client.get("/health").status_code == 200
    assert client.post("/webhook/process-email", json=payload).status_code == 200

    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", "change-me-in-production")
    assert client.post("/webhook/process-email", json=payload).status_code == 200

    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", "super-secret")
    assert client.post("/webhook/process-email", json=payload).status_code == 401
    assert (
        client.post(
            "/webhook/process-email",
            headers={"X-Webhook-Secret": "wrong"},
            json=payload,
        ).status_code
        == 401
    )

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.delenv("TENDERPULSE_FORCE_MOCK", raising=False)
    called_gemini = False

    def fake_post(*args: object, **kwargs: object) -> None:
        nonlocal called_gemini
        called_gemini = True
        raise req_lib.RequestException("network blocked in test")

    monkeypatch.setattr("src.ai_triage.requests.post", fake_post)
    ok = client.post(
        "/webhook/process-email",
        headers={"X-Webhook-Secret": "super-secret"},
        json={**payload, "force_mock": True},
    )
    assert ok.status_code == 200
    assert called_gemini is True


def test_process_email_and_digest_endpoints(
    authed_client: tuple[TestClient, dict[str, str]],
    tmp_path: Path,
) -> None:
    client, headers = authed_client

    resp = client.post(
        "/webhook/process-email",
        headers=headers,
        json={
            "message_id": "wh-001",
            "from": "przetargi@infra-budowa.example",
            "subject": "Zaproszenie do złożenia oferty: koparka 22t",
            "body": "Realizacja: Warszawa, woj. mazowieckie. Termin 2026-12-28.",
            "received_at": "2026-12-13T09:00:00Z",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["accepted"] is True
    assert resp.json()["sheet_row"]["PH"] == "JK"

    digest_mail = client.post(
        "/webhook/process-email",
        headers=headers,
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
    assert "main.py --mock" in digest_mail.json()["note"]
    assert digest_mail.json()["next_step"] == "POST attachment to /webhook/process-digest"

    xlsx_path = create_mock_excel_report(tmp_path / "digest.xlsx")
    with xlsx_path.open("rb") as handle:
        digest_resp = client.post(
            "/webhook/process-digest",
            headers=headers,
            files={
                "file": (
                    "digest.xlsx",
                    handle,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
    assert digest_resp.status_code == 200
    data = digest_resp.json()
    assert data["accepted_count"] == 3
    assert len(data["rows"]) == 3
    assert "ID" in data["rows"][0]

    bad = client.post(
        "/webhook/process-digest",
        headers=headers,
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 400
