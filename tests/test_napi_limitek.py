# tests/test_napi_limitek.py
"""A napi limitek származtatásának tesztjei.

HÁTTÉR: 2026-07-20-án a napi veszteséglimit $50 volt, miközben egyetlen trade
$184–737-et kockáztatott. Az első veszteséges trade (IWM, −$161) azonnal
leállította a napot, pedig utána a QQQ 5/6 pontos, vétó-mentes jelzést adott.
A limitek ezért a trade-enkénti kockázatból származnak, nem fix dollárból.
"""

import pytest

from strategy import napi_limitek


def test_limit_mindig_nagyobb_egy_trade_kockazatanal():
    """A LÉNYEG: a napi veszteséglimit nem lehet kisebb egy trade kockázatánál."""
    for portfolio in (10_000, 100_000, 500_000):
        for risk in (0.5, 1.0, 2.0):
            for szorzo in (1.0, 2.0, 3.0, 6.0):
                lim = napi_limitek(portfolio, risk, veszteseg_szorzo=szorzo)
                assert lim["napi_max_veszteseg"] >= lim["trade_kockazat"], (
                    f"a napi limit ({lim['napi_max_veszteseg']}) kisebb egy trade "
                    f"kockázatánál ({lim['trade_kockazat']})")


def test_a_2026_07_20_i_eset_javitva():
    """$100k tőke, 1% kockázat -> a napi limit jóval a régi $50 felett."""
    lim = napi_limitek(100_000, 1.0, veszteseg_szorzo=3.0)
    assert lim["trade_kockazat"] == 1_000
    assert lim["napi_max_veszteseg"] == 3_000
    assert lim["napi_max_veszteseg"] > 161, "a tegnapi −$161 nem állította volna le a napot"


def test_profitcel_magasabb_mint_a_veszteseglimit_alap():
    """A profitcél alapból magasabb szorzót kap: egy nyertes után ne álljon le a nap."""
    lim = napi_limitek(100_000, 1.0, veszteseg_szorzo=3.0, cel_szorzo=4.0)
    assert lim["napi_cel"] > lim["napi_max_veszteseg"]


def test_egy_nyertes_trade_nem_zarja_le_a_napot():
    """1:2 RR mellett egy nyertes = 2× trade-kockázat; a cél legyen ennél nagyobb."""
    lim = napi_limitek(100_000, 1.0, cel_szorzo=4.0)
    egy_nyertes = 2 * lim["trade_kockazat"]
    assert lim["napi_cel"] > egy_nyertes


@pytest.mark.parametrize("portfolio,risk,vart_kockazat", [
    (100_000, 1.0, 1_000),
    (50_000, 2.0, 1_000),
    (25_000, 0.5, 125),
    (10_000, 1.0, 100),
])
def test_trade_kockazat_szamitas(portfolio, risk, vart_kockazat):
    assert napi_limitek(portfolio, risk)["trade_kockazat"] == pytest.approx(vart_kockazat)


def test_szazalekos_kijelzes_helyes():
    """3× szorzó 1% kockázattal = a tőke 3%-a."""
    lim = napi_limitek(100_000, 1.0, veszteseg_szorzo=3.0, cel_szorzo=4.0)
    assert lim["veszteseg_pct_tokebol"] == pytest.approx(3.0)
    assert lim["cel_pct_tokebol"] == pytest.approx(4.0)


def test_aranyos_a_tokevel():
    """Kétszer akkora tőke -> kétszer akkora limitek."""
    kicsi = napi_limitek(50_000, 1.0)
    nagy = napi_limitek(100_000, 1.0)
    assert nagy["napi_max_veszteseg"] == pytest.approx(2 * kicsi["napi_max_veszteseg"])


def test_nulla_portfolio_nulla_limit():
    """Ismeretlen portfólió esetén a limit 0 = kikapcsolt, nem véletlen blokk."""
    lim = napi_limitek(0, 1.0)
    assert lim["napi_max_veszteseg"] == 0 and lim["napi_cel"] == 0


def test_veszteseglimit_a_toke_ertelmes_hanyada():
    """A bevett gyakorlat 2–3% napi drawdown-limit 1% trade-kockázat mellett."""
    lim = napi_limitek(100_000, 1.0, veszteseg_szorzo=3.0)
    assert 0.01 <= lim["napi_max_veszteseg"] / 100_000 <= 0.05
