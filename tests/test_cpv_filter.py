"""Tests for CPV classification and contextual exclusion filtering."""

from __future__ import annotations

from src.cpv_filter import evaluate_tender_row


def test_cpv_filter_accepts_excavator_and_excludes_rental() -> None:
    ok = evaluate_tender_row("Dostawa koparki gąsienicowej 25t", ["43261000-0"])
    assert ok.accepted is True
    assert ok.category == "koparki"

    rail_excavator = evaluate_tender_row("Dostawa koparki kolejowej dwudrogowej", ["43261000-0"])
    assert rail_excavator.accepted is True
    assert rail_excavator.category == "koparki"

    rental = evaluate_tender_row("Wynajem ładowarki kołowej", ["43250000-0"])
    assert rental.accepted is False
    assert "wynajem" in rental.reason.lower()


def test_cpv_filter_warranty_exception_and_leasing_flag() -> None:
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
