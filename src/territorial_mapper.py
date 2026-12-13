"""Territorial routing from voivodeship/county + equipment category to sales & service reps."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from unidecode import unidecode


@dataclass(frozen=True)
class RoutingAssignment:
    """Resolved sales representative (PH) and service advisor (WS) assignment."""

    ph_code: str
    ws_code: str
    ph_name: str
    ph_email: str
    ws_name: str
    ws_email: str
    cc_emails: tuple[str, ...]
    is_fallback: bool = False


def slugify(text: str) -> str:
    """Normalize Polish region/county names for deterministic lookup."""
    if not isinstance(text, str):
        return ""
    cleaned = re.sub(r"\(.*?\)", "", text)
    return unidecode(cleaned).lower().strip()


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def map_territory(
    voivodeship: str,
    county: str,
    machine_category: str,
    regions_map: dict[str, dict[str, str]],
    team_roster: dict[str, dict[str, str]],
) -> RoutingAssignment:
    """
    Assign regional PH/WS owners.
    Specialized rule: crushing/screening equipment routes to MINING_SPEC as lead PH,
    keeping the regional PH and WS in CC.
    """
    woj_slug = slugify(voivodeship)
    powiat_slug = slugify(county)

    base = regions_map.get(f"{woj_slug}|{powiat_slug}") if woj_slug else None
    if not base and woj_slug:
        base = regions_map.get(f"{woj_slug}|*")

    if not base:
        return RoutingAssignment(
            ph_code="UNASSIGNED",
            ws_code="UNASSIGNED",
            ph_name="Unassigned",
            ph_email="sales@nordic-heavy.example",
            ws_name="Unassigned",
            ws_email="service@nordic-heavy.example",
            cc_emails=(),
            is_fallback=True,
        )

    reg_ph = base.get("PH", "UNASSIGNED")
    reg_ws = base.get("WS", "UNASSIGNED")

    if machine_category in ("kruszarki", "przesiewacze", "kruszarki_przesiewacze"):
        lead_ph = "MINING_SPEC"
        cc_codes = tuple(dict.fromkeys([reg_ph, reg_ws]))
    else:
        lead_ph = reg_ph
        cc_codes = (reg_ws,)

    ph_info = team_roster.get(lead_ph, {"name": lead_ph, "email": "sales@nordic-heavy.example"})
    ws_info = team_roster.get(reg_ws, {"name": reg_ws, "email": "service@nordic-heavy.example"})
    cc_emails = tuple(
        team_roster[c]["email"]
        for c in cc_codes
        if c in team_roster and team_roster[c]["email"] != ph_info["email"]
    )

    return RoutingAssignment(
        ph_code=lead_ph,
        ws_code=reg_ws,
        ph_name=ph_info["name"],
        ph_email=ph_info["email"],
        ws_name=ws_info["name"],
        ws_email=ws_info["email"],
        cc_emails=cc_emails,
        is_fallback=False,
    )
