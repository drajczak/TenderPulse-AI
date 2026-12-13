"""Tests for territorial and specialist routing."""

from __future__ import annotations

from src.territorial_mapper import map_territory


def test_territorial_routing_mining_specialist_override(
    regions_map: dict[str, dict[str, str]],
    team_roster: dict[str, dict[str, str]],
) -> None:
    normal = map_territory("Małopolskie", "Kraków", "koparki", regions_map, team_roster)
    assert normal.ph_code == "MW"
    assert normal.ws_code == "KT"
    assert normal.is_fallback is False

    mining = map_territory("Małopolskie", "Kraków", "kruszarki_przesiewacze", regions_map, team_roster)
    assert mining.ph_code == "MINING_SPEC"
    assert "marek.wisniewski@nordic-heavy.example" in mining.cc_emails


def test_unknown_region_routes_to_unassigned(
    regions_map: dict[str, dict[str, str]],
    team_roster: dict[str, dict[str, str]],
) -> None:
    fallback = map_territory("Podlaskie", "Białystok", "koparki", regions_map, team_roster)
    assert fallback.is_fallback is True
    assert fallback.ph_code == "UNASSIGNED"
    assert fallback.ws_code == "UNASSIGNED"
