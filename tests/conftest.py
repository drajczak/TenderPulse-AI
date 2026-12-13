"""Shared pytest fixtures for TenderPulse AI."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.territorial_mapper import load_json
from src.webhook_server import app


@pytest.fixture(scope="session")
def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def regions_map(project_root: Path) -> dict[str, dict[str, str]]:
    return load_json(project_root / "data" / "mock_regions.json")


@pytest.fixture(scope="session")
def team_roster(project_root: Path) -> dict[str, dict[str, str]]:
    return load_json(project_root / "data" / "mock_team.json")


@pytest.fixture()
def authed_client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, dict[str, str]]:
    secret = "test-secret-123"  # noqa: S105
    monkeypatch.setenv("TENDERPULSE_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("TENDERPULSE_FORCE_MOCK", "1")
    return TestClient(app), {"X-TenderPulse-Secret": secret}
