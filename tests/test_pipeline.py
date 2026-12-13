"""Tests for end-to-end demo pipeline and cross-source deduplication."""

from __future__ import annotations

from pathlib import Path

from src.pipeline import ProcessedTender, deduplicate_tenders, run_demo_pipeline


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
