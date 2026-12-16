"""Tests for end-to-end demo pipeline and cross-source deduplication."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import time_machine
from openpyxl import Workbook

from src.pipeline import (
    ProcessedTender,
    deduplicate_tenders,
    parse_excel_digest,
    process_rfp_emails,
    run_demo_pipeline,
)


def test_demo_pipeline_uses_tmp_dirs_without_side_effects(
    project_root: Path,
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "output"
    digest_path = tmp_path / "mock_digest.xlsx"
    summary = run_demo_pipeline(
        project_root,
        force_mock=True,
        output_dir=out_dir,
        digest_path=digest_path,
    )
    assert summary["excel_accepted"] == 3
    assert summary["ai_rfp_accepted"] == 2
    assert summary["total_unique"] == 5
    assert Path(summary["json_export"]).exists()
    assert Path(summary["csv_export"]).exists()


def test_cross_source_deduplication_and_merge() -> None:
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


def test_excel_datetime_deadline_and_multi_cpv_dedup(
    tmp_path: Path,
    regions_map: dict[str, dict[str, str]],
    team_roster: dict[str, dict[str, str]],
) -> None:
    xlsx_path = tmp_path / "custom_digest.xlsx"
    wb = Workbook()
    ws = wb.active
    headers = ["ID", "Tytuł", "CPV", "Województwo", "Powiat", "Termin", "Link"]
    for col_idx, header in enumerate(headers, start=1):
        ws.cell(row=9, column=col_idx, value=header)
    ws.cell(row=10, column=1, value="TP-DT-1")
    ws.cell(row=10, column=2, value="Dostawa koparki gąsienicowej 25t")
    ws.cell(row=10, column=3, value="39000000-2, 43261000-0")
    ws.cell(row=10, column=4, value="Mazowieckie")
    ws.cell(row=10, column=5, value="Warszawa")
    ws.cell(row=10, column=6, value=datetime(2026, 12, 28, 0, 0))
    ws.cell(row=10, column=7, value="https://tenders.example/dt-1")
    wb.save(xlsx_path)

    excel_items = parse_excel_digest(xlsx_path, regions_map, team_roster)
    assert len(excel_items) == 1
    assert excel_items[0].category == "koparki"
    assert excel_items[0].deadline == "2026-12-28"

    email_items = process_rfp_emails(
        [
            {
                "message_id": "msg-dt-1",
                "from": "buyer@example.com",
                "subject": "Zaproszenie do złożenia oferty: koparka gąsienicowa 25t",
                "body": "Dostawa w Warszawie, woj. mazowieckie. Termin: 2026-12-28.",
                "received_at": "2026-12-13T09:00:00Z",
            }
        ],
        regions_map,
        team_roster,
        force_mock=True,
    )
    assert len(email_items) == 1
    assert email_items[0].source == "direct_rfp_ai (mock-heuristic)"

    # Align title words for fingerprint match
    aligned_email = ProcessedTender(
        **{
            **email_items[0].__dict__,
            "title": "Zaproszenie do złożenia oferty: koparki gąsienicowej 25t",
        }
    )
    merged = deduplicate_tenders(excel_items + [aligned_email])
    assert len(merged) == 1
    assert merged[0].source == "excel_digest+direct_rfp_ai (mock-heuristic)"


@time_machine.travel(datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc))
def test_pipeline_and_dedup_independent_of_wall_clock_date(
    project_root: Path,
    tmp_path: Path,
    regions_map: dict[str, dict[str, str]],
    team_roster: dict[str, dict[str, str]],
) -> None:
    out_dir = tmp_path / "future_output"
    digest_path = tmp_path / "future_digest.xlsx"
    summary = run_demo_pipeline(
        project_root,
        force_mock=True,
        output_dir=out_dir,
        digest_path=digest_path,
    )
    assert summary["excel_accepted"] == 3
    assert summary["ai_rfp_accepted"] == 2
    assert summary["total_unique"] == 5

    test_excel_datetime_deadline_and_multi_cpv_dedup(
        tmp_path,
        regions_map,
        team_roster,
    )
