"""Generates a synthetic Excel tender report (.xlsx) with headers on row 9."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

MOCK_DIGEST_ROWS = [
    (
        "TP-2026-1001",
        "Dostawa fabrycznie nowej koparki gąsienicowej 24t dla ZGK Mazowsze",
        "43261000-0",
        "Mazowieckie",
        "Warszawa",
        "2026-12-28",
        "https://tenders.nordic-heavy.example/TP-2026-1001",
    ),
    (
        "TP-2026-1002",
        "Wynajem krótkoterminowy ładowarki kołowej na 3 miesiące",
        "43250000-0",
        "Wielkopolskie",
        "Poznań",
        "2026-12-20",
        "https://tenders.nordic-heavy.example/TP-2026-1002",
    ),
    (
        "TP-2026-1003",
        "Zakup mobilnego przesiewacza dwupokładowego dla kopalni kruszyw",
        "43410000-8",
        "Małopolskie",
        "Tarnów",
        "2027-01-10",
        "https://tenders.nordic-heavy.example/TP-2026-1003",
    ),
    (
        "TP-2026-1004",
        "Dostawa części zamiennych i filtrów do maszyn budowlanych",
        "43261000-0",
        "Dolnośląskie",
        "Wrocław",
        "2026-12-19",
        "https://tenders.nordic-heavy.example/TP-2026-1004",
    ),
    (
        "TP-2026-1005",
        "Dostawa ładowarki kołowej klasy 18t dla zakładu komunalnego",
        "43250000-0",
        "Pomorskie",
        "Gdańsk",
        "2027-01-05",
        "https://tenders.nordic-heavy.example/TP-2026-1005",
    ),
]


def create_mock_excel_report(target_path: Path) -> Path:
    """Create a synthetic tender digest .xlsx matching the real row-9 header layout."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Przetargi"

    ws["A1"] = "Nordic Heavy Equipment — Synthetic Tender Digest (Demo)"
    ws["A2"] = "Generated automatically for local / CI verification"

    headers = ["ID", "Tytuł", "CPV", "Województwo", "Powiat", "Termin", "Link"]
    for col_idx, header in enumerate(headers, start=1):
        ws.cell(row=9, column=col_idx, value=header)

    for offset, row_data in enumerate(MOCK_DIGEST_ROWS, start=10):
        for col_idx, val in enumerate(row_data, start=1):
            ws.cell(row=offset, column=col_idx, value=val)

    wb.save(target_path)
    return target_path
