# tests/test_quote_megbizhatosag.py
"""A quote-megbízhatóság tesztjei — VALÓS, mért esetekkel (2026-07-22).

A PROBLÉMA: a spread-szűrő 6/6 pontos jelzéseket dobott el széles spread miatt.
Az ingyenes Alpaca csomag az IEX feedet adja — EGYETLEN tőzsde könyve (a
forgalom ~2-3%-a), ami a valós NBBO-nál sokkal szélesebb lehet.

A CSAPDA, amibe majdnem beleestünk: kézenfekvő szabálynak tűnt, hogy
"valós spread sosem nagyobb az ATR-nél". A mért adatok megcáfolják:

    papír  ár        ATR (ár %-ában)  gyertya-forgalom  mért spread
    INLF   $4,54     13,59%           $16,8M            15,03%
    SNDK   $1554     1,37%            $797,4M           2,12%

Az ATR-arány mindkettőt "irreálisnak" mondaná (126% ill. 154%) — és átengedné
az INLF-et. Csakhogy az INLF egy alacsony közkézhányadú papír, aznap +38%
egy óra alatt: NÁLA A 15% SPREAD VALÓS, és a szűrőnek meg KELL fognia.
A SNDK viszont $797M/gyertya forgalommal fizikailag nem lehet 2%-os spreadű.

Tehát a megkülönböztető a FORGALOM, nem az ATR-arány.

ASZIMMETRIA: a téves felülbírálás drágább, mint a téves blokkolás. Egy
kihagyott trade nem kerül pénzbe; egy valóban 15%-os spreaden nyitott pozíció
igen. Ezért csak nagyon szűk feltétellel bíráljuk felül a mérést.
"""

import pytest

import execution as ex


def q(bid, ask, bid_size=100, ask_size=100):
    mid = (bid + ask) / 2.0
    return {"elerheto": True, "bid": bid, "ask": ask, "mid": mid,
            "spread": ask - bid, "spread_pct": (ask - bid) / mid * 100,
            "bid_size": bid_size, "ask_size": ask_size, "feed": "iex"}


# ============================================================================
# A KÉT VALÓS ESET — ellentétes verdikttel. Ez a fájl lényege.
# ============================================================================
def test_inlf_valos_szeles_spread_TOVABBRA_IS_blokkol():
    """INLF: kis forgalom (16,8M) + extrém ATR (13,6%) -> a spread VALÓS.

    Ez a legfontosabb teszt: itt kell a szűrőnek megvédenie a tőkét.
    Ha ez elbukik, a bot egy 15%-os spreaden lép be egy futó mikrocapbe.
    """
    ar, atr, forgalom = 4.54, 0.5421, 16.8e6
    quote = q(ar - 0.341, ar + 0.341)                 # 15,03% spread
    megbizhato, _ = ex.quote_megbizhato(quote, atr, ar, forgalom)
    assert megbizhato, "kis forgalmú papír valós spreadjét mérési hibának vette"

    ok, indok = ex.spread_ok(quote, atr, referencia_ar=ar, bar_forgalom=forgalom)
    assert not ok, "az INLF-et át kellett volna engednie? NEM — ez valós spread"
    assert "spread" in indok


def test_sndk_meresi_hiba_NEM_blokkol():
    """SNDK: $797M/gyertya forgalom mellett 2,12% spread fizikailag lehetetlen."""
    ar, atr, forgalom = 1554.63, 21.693, 797.4e6
    quote = q(ar - 16.75, ar + 16.75)                 # 2,12% spread
    megbizhato, mert = ex.quote_megbizhato(quote, atr, ar, forgalom)
    assert not megbizhato, "a nagy forgalmú papír abszurd quote-ját elhitte"
    assert "irreális" in mert

    ok, _ = ex.spread_ok(quote, atr, referencia_ar=ar, bar_forgalom=forgalom)
    assert ok, "a mérési hiba miatt blokkolt egy likvid papírt"


# ============================================================================
# további valós minták
# ============================================================================
def test_yfi_valos_kripto_illikviditas_blokkol():
    """YFI/USD: a spread az ATR 61%-a volt, forgalom-adat nincs -> hiszünk a mérésnek."""
    ar, atr = 2138.93, 5.99
    quote = q(ar - 9.15, ar + 9.15)
    assert ex.quote_megbizhato(quote, atr, ar, None)[0]
    ok, _ = ex.spread_ok(quote, atr, referencia_ar=ar)
    assert not ok


def test_likvid_papir_normalis_spreadje_atmegy():
    """SMCI: $211M/gyertya, 2 cent spread -> minden rendben, belépünk."""
    ar, atr, forgalom = 31.71, 0.691, 211.1e6
    quote = q(31.70, 31.72)
    assert ex.quote_megbizhato(quote, atr, ar, forgalom)[0]
    assert ex.spread_ok(quote, atr, referencia_ar=ar, bar_forgalom=forgalom)[0]


@pytest.mark.parametrize("nev,ar,forgalom", [
    ("MU", 965.30, 1230.6e6), ("QQQ", 705.73, 1606.7e6),
    ("NVDA", 207.29, 850.0e6), ("AAPL", 324.83, 341.9e6),
])
def test_nagy_forgalmu_papirok_abszurd_quote_ja_nem_vetoz(nev, ar, forgalom):
    """Ezeken a papírokon a valós spread mindig pár bázispont."""
    quote = q(ar * 0.99, ar * 1.01)                   # 2% — lehetetlen
    assert not ex.quote_megbizhato(quote, ar * 0.01, ar, forgalom)[0], nev


@pytest.mark.parametrize("nev,ar,atr,forgalom", [
    ("AEHL", 0.84, 0.106, 7.9e6), ("CHAI", 0.49, 0.057, 1.3e6),
    ("SXTC", 2.04, 0.472, 0.3e6), ("LABT", 3.84, 1.235, 6.6e6),
])
def test_kis_forgalmu_papirok_szeles_spreadje_valos(nev, ar, atr, forgalom):
    """Mikrocapeknél a széles spread valós — a szűrőnek meg kell fognia."""
    quote = q(ar * 0.95, ar * 1.05)                   # 10%
    assert ex.quote_megbizhato(quote, atr, ar, forgalom)[0], nev
    assert not ex.spread_ok(quote, atr, referencia_ar=ar, bar_forgalom=forgalom)[0], nev


# ============================================================================
# egyéb hibaminták
# ============================================================================
def test_elavult_quote_felismerese():
    quote = q(28.00, 28.02)
    megbizhato, mert = ex.quote_megbizhato(quote, 0.69, 31.27, 211e6)
    assert not megbizhato and "elsodródott" in mert


def test_ures_konyv_oldal():
    quote = q(31.26, 31.28, bid_size=0, ask_size=500)
    megbizhato, mert = ex.quote_megbizhato(quote, 0.69, 31.27, 211e6)
    assert not megbizhato and "üres" in mert


def test_nincs_quote_nem_blokkol():
    """Meglévő alapelv: amit nem tudunk mérni, az nem vétózhat."""
    assert ex.spread_ok({"elerheto": False}, 1.0)[0]
    assert not ex.quote_megbizhato({"elerheto": False})[0]


def test_forgalom_nelkul_hiszunk_a_meresnek():
    """Forgalom-adat híján NEM bírálunk felül — az óvatosabb irány."""
    quote = q(4.20, 4.88)
    assert ex.quote_megbizhato(quote, 0.54, 4.54, None)[0]
    assert not ex.spread_ok(quote, 0.54, referencia_ar=4.54)[0]


def test_hianyzo_atr_nem_dob_hibat():
    quote = q(4.20, 4.88)
    assert ex.quote_megbizhato(quote, None, 4.54, None)[0] is True


# ============================================================================
# limit ár ág
# ============================================================================
def test_nem_hiheto_quote_eseten_friss_arbol_szamol_limitet():
    """Rossz quote mid-jéből számolt limit ugyanolyan rossz lenne."""
    ar, atr, forgalom = 1554.63, 21.693, 797.4e6
    quote = q(ar - 16.75, ar + 16.75)
    limit, forras = ex.belepesi_limit_ar(quote, "VÉTEL", ex.MOD_MID, symbol="SNDK",
                                         atr=atr, referencia_ar=ar,
                                         bar_forgalom=forgalom)
    assert forras == "friss_ar"
    assert ar < limit <= ar * 1.01
    assert limit == round(limit, 2), "sub-penny limit ár"


def test_hiheto_quote_eseten_a_quote_bol_szamol():
    ar, atr, forgalom = 31.71, 0.691, 211.1e6
    limit, forras = ex.belepesi_limit_ar(q(31.70, 31.72), "VÉTEL", ex.MOD_MID,
                                         symbol="SMCI", atr=atr, referencia_ar=ar,
                                         bar_forgalom=forgalom)
    assert forras == "quote"
    assert limit == pytest.approx(31.71, abs=0.01)


def test_tartalek_limit_short_iranyban():
    limit = ex.tartalek_limit_ar(100.0, "ELADÁS", puffer_pct=0.3, symbol="AMD")
    assert limit is not None and limit < 100.0


def test_tartalek_limit_ervenytelen_bemenetre():
    assert ex.tartalek_limit_ar(0, "VÉTEL") is None
    assert ex.tartalek_limit_ar(100.0, "KIVÁRÁS") is None


def test_semmi_quote_es_semmi_ar_eseten_nincs_limit():
    limit, forras = ex.belepesi_limit_ar({"elerheto": False}, "VÉTEL",
                                         referencia_ar=None)
    assert limit is None and forras is None


# ============================================================================
# a küszöbök védelme — ha valaki elállítja, ez mondja meg, mit ront el
# ============================================================================
def test_a_kuszobok_a_valos_eseteket_valasztjak_szet():
    assert ex.LIKVID_FORGALOM_USD == 100_000_000
    assert ex.LIKVID_MAX_SPREAD_PCT == 0.5
    # INLF forgalma a küszöb ALATT -> a mérésnek hiszünk (blokkol)
    assert 16.8e6 < ex.LIKVID_FORGALOM_USD
    # SNDK forgalma FÖLÖTTE, spreadje a határ fölött -> mérési hiba
    assert 797.4e6 >= ex.LIKVID_FORGALOM_USD and 2.12 > ex.LIKVID_MAX_SPREAD_PCT
