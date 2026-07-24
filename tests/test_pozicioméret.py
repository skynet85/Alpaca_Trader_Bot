# tests/test_pozicioméret.py
"""A pozícióméretezés tesztjei.

HÁTTÉR: 2026-07-20-án az IWM short a portfólió 99,9%-át tette ki, mert a
%-os kitettség-limit CSAK a B ágra volt bekötve, az A ágra nem. Ott csak a
"ne vegyél többet, mint amennyi pénzed van" korlát élt. Azóta mindkét ágon
a kockázat-alapú méret és a kitettség-limit közül a KISEBBIK érvényes.
"""

import pytest

from strategy import risk_based_qty


def meretez(portfolio, price, atr, risk_pct, sl_atr, max_position_pct):
    """Az app.py méretezési logikája, izoláltan."""
    max_qty = int(portfolio * (max_position_pct / 100.0) // price) if price > 0 else 0
    kockazat_qty = risk_based_qty(portfolio, price, atr, risk_pct=risk_pct, sl_atr=sl_atr)
    qty = min(kockazat_qty, max_qty)
    return qty, kockazat_qty, max_qty


# ------------------------------------------------- a valódi eset, ami a hibát adta
def test_iwm_eset_a_limit_most_mar_vag():
    """Az eredeti adatok: $100k tőke, IWM $292.83, ATR 1.08, 1% kockázat."""
    qty, kockazat_qty, max_qty = meretez(100_000, 292.83, 1.0801, 1.0, 2.0, 25)
    kitettseg = qty * 292.83
    assert qty == max_qty, "a kitettség-limitnek kell vágnia"
    assert kitettseg <= 100_000 * 0.25 + 293, "max 25% kitettség"
    # a régi (hibás) viselkedés 341 db = 99,9% volt
    assert qty < 341, f"a javítás után kevesebbnek kell lennie, mint 341 (kapott: {qty})"


def test_regi_hiba_nem_ismetlodhet():
    """Semmilyen paraméterezésnél nem mehet a kitettség a limit fölé."""
    for portfolio in (10_000, 100_000, 500_000):
        for price in (30.0, 292.83, 700.0):
            for atr in (0.2, 1.08, 5.0):
                for limit in (10, 25, 50):
                    qty, _, _ = meretez(portfolio, price, atr, 1.0, 2.0, limit)
                    kitettseg = qty * price
                    assert kitettseg <= portfolio * (limit / 100.0) + price, (
                        f"túllépés: {kitettseg} > {portfolio * limit / 100}")


# ------------------------------------------------------------ melyik korlát nyer
def test_kis_atr_eseten_a_limit_a_szukebb():
    """Szűk stop -> a kockázat-alapú méret nagy -> a kitettség-limit vág."""
    qty, kockazat_qty, max_qty = meretez(100_000, 100.0, 0.1, 1.0, 2.0, 25)
    assert kockazat_qty > max_qty and qty == max_qty


def test_nagy_atr_eseten_a_kockazat_a_szukebb():
    """Széles stop -> kevés darab fér a kockázatba -> a kockázat-alapú méret vág."""
    qty, kockazat_qty, max_qty = meretez(100_000, 100.0, 20.0, 1.0, 2.0, 25)
    assert kockazat_qty < max_qty and qty == kockazat_qty


def test_a_kockazat_sosem_lepi_tul_a_celt():
    """A tényleges kockázat sosem nagyobb a beállított %-nál."""
    portfolio, price, atr, risk, sl = 100_000, 292.83, 1.0801, 1.0, 2.0
    qty, _, _ = meretez(portfolio, price, atr, risk, sl, 25)
    tenyleges = qty * sl * atr
    assert tenyleges <= portfolio * risk / 100 + 1


# ------------------------------------------------------------------ határesetek
def test_tul_dragа_papir_nulla_darab():
    qty, _, _ = meretez(1_000, 5_000.0, 10.0, 1.0, 2.0, 25)
    assert qty == 0


@pytest.mark.parametrize("limit", [1, 5, 10, 25, 50, 100])
def test_limit_aranyos(limit):
    qty, _, _ = meretez(100_000, 100.0, 0.05, 1.0, 2.0, limit)
    assert qty == pytest.approx(limit * 10, rel=0.02)  # 100k * limit% / 100 USD


def test_nulla_portfolio():
    assert meretez(0, 100.0, 1.0, 1.0, 2.0, 25)[0] == 0
