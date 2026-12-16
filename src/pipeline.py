"""End-to-end TenderPulse AI ingestion, deduplication, routing, and export pipeline."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from unidecode import unidecode

from src.ai_triage import analyze_email, normalize_date
from src.cpv_filter import evaluate_tender_row
from src.mock_generator import create_mock_excel_report
from src.territorial_mapper import load_json, map_territory, slugify


@dataclass(frozen=True)
class ProcessedTender:
    tender_id: str
    source: str  # "excel_digest" | "direct_rfp_ai (<ai_mode>)"
    title: str
    category: str
    cpv: str
    voivodeship: str
    county: str
    deadline: str
    ph_code: str
    ph_email: str
    ws_code: str
    cc_emails: list[str]
    win_score: int | None
    risk_flags: list[str]
    link: str


def to_sheet_row(tender: ProcessedTender) -> dict[str, Any]:
    """Convert a ProcessedTender into the canonical flat Google Sheets row dict."""
    return {
        "ID": tender.tender_id,
        "Source": tender.source,
        "Title": tender.title,
        "Category": tender.category,
        "CPV": tender.cpv,
        "Voivodeship": tender.voivodeship,
        "County": tender.county,
        "Deadline": tender.deadline,
        "WinScore": tender.win_score,
        "RiskFlags": ", ".join(tender.risk_flags),
        "PH": tender.ph_code,
        "WS": tender.ws_code,
    }


def _cell_value(row: tuple[Any, ...], col_idx: dict[str, int], col_name: str) -> str:
    idx = col_idx.get(col_name)
    return str(row[idx] or "").strip() if idx is not None and idx < len(row) else ""


def _normalize_excel_deadline(raw_val: Any) -> str:
    if isinstance(raw_val, datetime):
        return raw_val.date().isoformat()
    if isinstance(raw_val, date):
        return raw_val.isoformat()
    if isinstance(raw_val, str):
        return normalize_date(raw_val)
    return ""


def parse_excel_digest(
    xlsx_path: Path,
    regions_map: dict,
    team_roster: dict,
    header_row: int = 9,
) -> list[ProcessedTender]:
    """Read an Excel digest starting at header_row, filter by CPV, and assign territory."""
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        ws = wb.active

        header_rows = list(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True))
        headers = [str(val or "").strip() for val in (header_rows[0] if header_rows else ())]
        col_idx = {name: idx for idx, name in enumerate(headers)}

        results: list[ProcessedTender] = []
        for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
            if not any(row):
                continue

            tender_id = _cell_value(row, col_idx, "ID")
            title = _cell_value(row, col_idx, "Tytuł")
            cpv_raw = _cell_value(row, col_idx, "CPV")
            woj = _cell_value(row, col_idx, "Województwo")
            county = _cell_value(row, col_idx, "Powiat")
            dl_idx = col_idx.get("Termin")
            raw_deadline = row[dl_idx] if dl_idx is not None and dl_idx < len(row) else None
            deadline = _normalize_excel_deadline(raw_deadline)
            link = _cell_value(row, col_idx, "Link")

            cpv_codes = [code for code in re.split(r"[,;\s]+", cpv_raw) if code]
            check = evaluate_tender_row(title=title, cpv_codes=cpv_codes)
            if not check.accepted or not check.category:
                continue

            routing = map_territory(woj, county, check.category, regions_map, team_roster)
            flags = list(check.flags)
            if routing.is_fallback:
                flags.append("ROUTING_FALLBACK")
            results.append(
                ProcessedTender(
                    tender_id=tender_id,
                    source="excel_digest",
                    title=title,
                    category=check.category,
                    cpv=cpv_raw,
                    voivodeship=woj,
                    county=county,
                    deadline=deadline,
                    ph_code=routing.ph_code,
                    ph_email=routing.ph_email,
                    ws_code=routing.ws_code,
                    cc_emails=list(routing.cc_emails),
                    win_score=None,
                    risk_flags=flags,
                    link=link,
                )
            )
        return results
    finally:
        wb.close()


def process_rfp_emails(
    emails: list[dict[str, Any]],
    regions_map: dict,
    team_roster: dict,
    force_mock: bool = False,
) -> list[ProcessedTender]:
    """Run AI triage on unstructured emails and route qualified RFPs."""
    results: list[ProcessedTender] = []
    for mail in emails:
        triage = analyze_email(mail, force_mock=force_mock)
        if not triage.is_relevant or triage.classification != "DIRECT_RFP_INVITATION":
            continue

        routing = map_territory(
            triage.voivodeship,
            triage.county,
            triage.equipment_category,
            regions_map,
            team_roster,
        )
        flags = list(triage.risk_flags)
        if routing.is_fallback and "ROUTING_FALLBACK" not in flags:
            flags.append("ROUTING_FALLBACK")
        results.append(
            ProcessedTender(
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
                risk_flags=flags,
                link=f"mailto:{mail.get('from', '')}",
            )
        )
    return results


_FINGERPRINT_NOISE_WORDS = frozenset(
    {
        "dostawa",
        "zakup",
        "zapytanie",
        "ofertowe",
        "zaproszenie",
        "do",
        "zlozenia",
        "oferty",
        "pilne",
    }
)


def tender_fingerprint(tender: ProcessedTender) -> str:
    """Build an approximate cross-source key from normalized title, deadline, and region."""
    if not tender.deadline:
        return ""
    norm_title = re.sub(r"[^a-z0-9\s]", " ", unidecode(tender.title).lower())
    tokens = [tok for tok in norm_title.split() if tok and tok not in _FINGERPRINT_NOISE_WORDS]
    if not tokens:
        return ""
    return f"{''.join(tokens)}|{tender.deadline}|{slugify(tender.voivodeship)}"


def _merge_tenders(primary: ProcessedTender, duplicate: ProcessedTender) -> ProcessedTender:
    merged_flags = list(dict.fromkeys([*primary.risk_flags, *duplicate.risk_flags]))
    source_parts = [s for s in dict.fromkeys([primary.source, duplicate.source]) if s]
    merged_source = "+".join(source_parts)
    merged_score = primary.win_score if primary.win_score is not None else duplicate.win_score
    return replace(
        primary,
        source=merged_source,
        win_score=merged_score,
        risk_flags=merged_flags,
    )


def deduplicate_tenders(items: list[ProcessedTender]) -> list[ProcessedTender]:
    """Deduplicate by tender_id or non-empty fingerprint, merging metadata from duplicates."""
    unique: list[ProcessedTender] = []
    by_id: dict[str, int] = {}
    by_fp: dict[str, int] = {}

    for item in items:
        fp = tender_fingerprint(item)
        existing_idx = by_id.get(item.tender_id)
        if existing_idx is None and fp:
            existing_idx = by_fp.get(fp)

        if existing_idx is not None:
            unique[existing_idx] = _merge_tenders(unique[existing_idx], item)
            continue

        idx = len(unique)
        unique.append(item)
        if item.tender_id:
            by_id[item.tender_id] = idx
        if fp:
            by_fp[fp] = idx

    return unique


def export_outputs(tenders: list[ProcessedTender], output_dir: Path) -> tuple[Path, Path, int]:
    """Write JSON export, CSV export, and per-rep email draft previews."""
    output_dir.mkdir(parents=True, exist_ok=True)
    drafts_dir = output_dir / "email_drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)

    json_path = output_dir / "tenders_sheet_export.json"
    json_path.write_text(
        json.dumps([asdict(t) for t in tenders], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    csv_path = output_dir / "tenders_report.csv"
    fieldnames = list(ProcessedTender.__dataclass_fields__.keys())
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for t in tenders:
            row = asdict(t)
            row["cc_emails"] = ", ".join(t.cc_emails)
            row["risk_flags"] = ", ".join(t.risk_flags)
            writer.writerow(row)

    by_rep: dict[str, list[ProcessedTender]] = {}
    for t in tenders:
        by_rep.setdefault(t.ph_email, []).append(t)

    for rep_email, rep_tenders in by_rep.items():
        safe_name = rep_email.split("@")[0].replace(".", "_")
        draft_file = drafts_dir / f"draft_{safe_name}.md"
        lines = [
            f"# TenderPulse AI — Daily Digest for `{rep_email}`",
            "",
            f"Qualified opportunities: **{len(rep_tenders)}**",
            "",
        ]
        for t in rep_tenders:
            score_txt = f" | Win Score: **{t.win_score}/100**" if t.win_score is not None else ""
            flags_txt = f" | Flags: `{', '.join(t.risk_flags)}`" if t.risk_flags else ""
            lines.append(
                f"- **[{t.tender_id}]** {t.title} (`{t.category}`, {t.voivodeship}/{t.county}) "
                f"— Termin: `{t.deadline}`{score_txt}{flags_txt}"
            )
        draft_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return json_path, csv_path, len(by_rep)


def run_demo_pipeline(
    project_root: Path,
    force_mock: bool = True,
    output_dir: Path | None = None,
    digest_path: Path | None = None,
) -> dict[str, Any]:
    """Run the full synthetic demo pipeline end-to-end."""
    regions_map = load_json(project_root / "data" / "mock_regions.json")
    team_roster = load_json(project_root / "data" / "mock_team.json")

    resolved_output_dir = output_dir or (project_root / "output")
    mock_xlsx = digest_path or (resolved_output_dir / "mock_tender_digest.xlsx")
    if not mock_xlsx.exists():
        create_mock_excel_report(mock_xlsx)

    excel_tenders = parse_excel_digest(mock_xlsx, regions_map, team_roster)
    rfp_emails = load_json(project_root / "examples" / "mock_rfp_emails.json")
    ai_tenders = process_rfp_emails(rfp_emails, regions_map, team_roster, force_mock=force_mock)

    combined = deduplicate_tenders(excel_tenders + ai_tenders)
    json_path, csv_path, draft_count = export_outputs(combined, resolved_output_dir)

    return {
        "excel_accepted": len(excel_tenders),
        "ai_rfp_accepted": len(ai_tenders),
        "total_unique": len(combined),
        "drafts_generated": draft_count,
        "json_export": str(json_path),
        "csv_export": str(csv_path),
    }
