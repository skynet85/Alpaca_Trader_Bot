# tests/test_iex_spread_profitvedo.py
"""Két VALÓS ÉLES ESET (2026-08-17) rögzítése tesztként.

1) IEX-SPREAD MŰTERMÉK
   Az AMD-re a bot ezt mérte: bid 512,89 / ask 515,00 -> spread $2,11.
   Ez az ár 0,41%-a (a 0,5%-os hihetőségi küszöb ALATT), de az ATR 57%-a.
   Ezért "hihetőnek" minősült, és MEGBLOKKOLT egy egyébként érvényes belépést —
   miközben egy AMD-méretű papírnak a valóságban centes spreadje van; a $2,11
   az IEX egyetlen tőzsdés, vékony könyvének műterméke.
   TANULSÁG: magas árú papírnál az ÁR-arányos mérce vak. Kell az ATR-arányos is.

2) PROFIT-VÉDŐ SKÁLÁZÁSA
   A fix $150-os aktiválási szint egy $101k-s számlán 0,15% — zajszint. Aznap a
   nap +$181-ig ment, majd egy $0,38/részvényes visszahúzódás kiváltotta a
   kiszállást +$89-nél, 15 perccel a belépés után.
   TANULSÁG: a szintnek a TŐKÉVEL (trade-kockázattal) kell skálázódnia.
"""

import pytest

import execution as ex


def _quote(bid, ask, bid_size=100, ask_size=100, feed="iex"):
    mid = (bid + ask) / 2
    return {"elerheto": True, "bid": bid, "ask": ask, "mid": mid,
            "bid_size": bid_size, "ask_size": ask_size,
            "spread": ask - bid, "spread_pct": (ask - bid) / mid * 100, "feed": feed}


# ══════════════════════════════════════════════ 1) IEX-spread hihetőség
def test_amd_valos_eset_muterméknek_minosul():
    """A 2026-08-17-i AMD quote: likvid papíron az ATR 57%-a -> mérési hiba."""
    q = _quote(512.89, 515.00)
    atr = 3.70                       # a $2,11 spread ekkor az ATR ~57%-a
    megbizhato, indok = ex.quote_megbizhato(q, atr=atr, referencia_ar=513.70,
                                            bar_forgalom=150e6)
    assert megbizhato is False
    assert "irreális spread" in indok


def test_amd_eset_nem_blokkol_belepest():
    """A LÉNYEG: a megbízhatatlan mérés NEM vétózhat (graceful degradation)."""
    q = _quote(512.89, 515.00)
    ok, _ = ex.spread_ok(q, atr=3.70, referencia_ar=513.70, bar_forgalom=150e6)
    assert ok is True, "IEX-műtermék nem blokkolhat valós belépést"


def test_illikvid_papir_szeles_spreadje_TOVABBRA_IS_blokkol():
    """REGRESSZIÓ-VÉDELEM: a javítás NEM lazíthatja fel az illikvid papírok szűrését.

    Az INLF-típusú eset (alacsony forgalom, valóban 15%-os spread) a mérés szerint
    VALÓS — ott hinnünk kell a quote-nak, és blokkolni kell.
    """
    q = _quote(10.00, 11.50)                      # 15%-os spread
    megbizhato, _ = ex.quote_megbizhato(q, atr=1.0, referencia_ar=10.75,
                                        bar_forgalom=16.8e6)   # ILLIKVID
    assert megbizhato is True, "illikvid papírnál hiszünk a mérésnek"
    ok, indok = ex.spread_ok(q, atr=1.0, referencia_ar=10.75, bar_forgalom=16.8e6)
    assert ok is False and "túl széles" in indok


def test_likvid_papir_ar_aranyos_szabalya_valtozatlan():
    """A régi (ár-arányos) felülbírálás is működik: SNDK-típusú eset."""
    q = _quote(100.00, 102.12)                    # 2,1%-os spread
    megbizhato, indok = ex.quote_megbizhato(q, atr=50.0, referencia_ar=101.0,
                                            bar_forgalom=797e6)
    assert megbizhato is False and "irreális spread" in indok


def test_likvid_de_normal_spread_hiheto_marad():
    """Ne bírálj felül mindent: egy szűk spread likvid papíron VALÓS mérés."""
    q = _quote(512.99, 513.01)                    # 2 centes spread
    megbizhato, _ = ex.quote_megbizhato(q, atr=3.70, referencia_ar=513.0,
                                        bar_forgalom=150e6)
    assert megbizhato is True


def test_forgalom_adat_nelkul_nincs_felulbiralas():
    """Ha nem tudjuk a forgalmat, NEM bírálunk felül — inkább hiszünk a mérésnek.
    (A felülbírálás veszélyesebb, mint a téves blokkolás.)"""
    q = _quote(512.89, 515.00)
    megbizhato, _ = ex.quote_megbizhato(q, atr=3.70, referencia_ar=513.70,
                                        bar_forgalom=None)
    assert megbizhato is True


def test_egy_centes_spread_atr_aranya_meg_blokkolhat():
    """DOKUMENTÁLT VISELKEDÉS (nem hiba, de tudni kell róla):
    egy 1 centes — vagyis a fizikailag legszűkebb — spread is meghaladhatja az
    ATR 10%-át, ha az ATR nagyon kicsi. Ilyenkor a bot kihagyja a papírt.
    2026-08-17-én 7 blokkolásból 4 ilyen volt.
    """
    q = _quote(10.69, 10.70)
    ok, indok = ex.spread_ok(q, atr=0.083, referencia_ar=10.70, bar_forgalom=30e6)
    assert ok is False and "ATR" in indok


# ══════════════════════════════════════════════ 2) profit-védő skálázása
def auto_aktivalas(portfolio, risk_pct, szorzo):
    """Az app.py automatikus aktiválási szintje (1R × szorzó)."""
    return round(portfolio * (risk_pct / 100.0) * szorzo, 2)


@pytest.mark.parametrize("toke,vart", [
    (10_000, 100.0), (50_000, 500.0), (101_000, 1010.0), (250_000, 2500.0),
])
def test_aktivalasi_szint_a_tokevel_skalazodik(toke, vart):
    assert auto_aktivalas(toke, 1.0, 1.0) == pytest.approx(vart)


def test_a_valos_2026_08_17_i_nap_nem_zart_volna_ilyen_korán():
    """A konkrét eset: $101k tőke, a nap +$181-ig ment.

    Fix $150-nál a védelem ÉLESEDETT (181 > 150), és a csúcs 50%-a (=$90) alatt
    kiszállt. Az automatikus szinttel (1R = $1010) a védelem EL SEM ÉRTE volna az
    élesedési küszöböt, tehát nem vágta volna le a pozíciót.
    """
    from strategy import profit_vedelem_stop
    toke, csucs, most = 101_000.0, 181.03, 89.07

    ki_fix, _ = profit_vedelem_stop(most, csucs, aktivalas_usd=150.0, megtart_pct=50.0)
    assert ki_fix is True, "a fix $150 kiváltotta a kiszállást (ez történt élesben)"

    auto = auto_aktivalas(toke, 1.0, 1.0)          # $1 010
    ki_auto, _ = profit_vedelem_stop(most, csucs, aktivalas_usd=auto, megtart_pct=50.0)
    assert ki_auto is False, "az automatikus szintnél a védelem még nem élesedik"


def test_auto_szint_nagy_nyeresegnel_TOVABBRA_IS_ved():
    """A skálázás nem kapcsolja KI a védelmet — csak arányossá teszi.
    $101k tőkén egy +$3000-es csúcs után a visszaesés továbbra is kiszállat."""
    from strategy import profit_vedelem_stop
    auto = auto_aktivalas(101_000, 1.0, 1.0)       # $1 010
    ki, kuszob = profit_vedelem_stop(1400.0, 3000.0, aktivalas_usd=auto, megtart_pct=50.0)
    assert ki is True and kuszob == pytest.approx(1500.0)
