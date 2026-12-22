# tests/test_zaras_elotti_or.py
"""A ZÁRÁS ELŐTTI FIGYELMEZTETÉS — a felügyelő új, bot-független őre.

MIÉRT EZ A LEGFONTOSABB (2026-09-23-i teljes napló-átvizsgálás):

    Az 56 pozíció-zárásból a napvégi AUTOMATIKA mindössze 4-szer futott le
    (2026-08-11 és 08-19, mindkétszer 21:50-kor). A maradék 52:
        37  kézi zárás
        11  profit-védő
         4  kill switch
    Vagyis a napvégi biztonságot a gyakorlatban a KÉZI ZÁRÁS adja, nem az automatika.

    Öt éjszakán maradt bent pozíció — a kereskedési napok ~12%-a:
        07-21 (GLD, IWM, TSLA) · 07-28 (NVDA) · 08-12 (IREN) ·
        08-26 (TSLA) · 09-16 (MSTR)
    A 09-16-i MSTR ára: tervezett $527 helyett $1 263, mert a nyitás átgapelt
    a stopon (130,90 a 127,35-ös stop helyett).

A RÉS, amit ez az őr betöm: a meglévő 'őrizetlen pozíció' ellenőrzés CSAK akkor
néz körül, ha a bot ÁLL (nincs vagy elavult a szívdobbanás). 2026-09-16-án viszont
a bot FUTOTT — friss szívdobbanással —, csak épp nem zárt. Arra a helyzetre eddig
SEMMI nem figyelt.

TERVEZÉSI ELV: az őr külön folyamatban fut (nem függ a böngészőtől és a Streamlit
ciklusától), és SEMMIT nem kereskedik — csak riaszt, időben. A zárás marad emberi
vagy a bot döntése.
"""

import pytest


KUSZOB = 20          # a --zaras-figyelmeztetes alapértéke (perc)


def kell_riasztani(hatra_perc, poziciok, kuszob=KUSZOB):
    """A felugyelo.py 4. ellenőrzésének reprodukciója."""
    if kuszob == 0:
        return False
    if hatra_perc is None:
        return False
    return bool(poziciok) and hatra_perc <= kuszob


# ══════════════════════════════════════ a 2026-09-16-i helyzet
def test_zaras_elott_nyitott_pozicio_RIASZT():
    """Az MSTR 21:05-kor nyílt; 20 perccel a zárás előtt még bent volt."""
    assert kell_riasztani(20, ["MSTR 207 db"]) is True


def test_kozvetlenul_zaras_elott_is_riaszt():
    assert kell_riasztani(3, ["MSTR 207 db"]) is True


def test_a_riasztas_a_bot_allapotatol_FUGGETLEN():
    """A LÉNYEG: 2026-09-16-án a bot FUTOTT (friss szívdobbanás), csak nem zárt.
    Ez az őr nem kérdezi, fut-e a bot — a brókert kérdezi."""
    assert kell_riasztani(15, ["MSTR 207 db"]) is True


# ══════════════════════════════════════ a jó eset: nincs mit jelezni
def test_nincs_pozicio_nincs_riasztas():
    """Ha a bot (vagy te) már lezárt, csend van — ez a normális nap vége."""
    assert kell_riasztani(5, []) is False


def test_nap_kozben_nem_zaklat():
    """Négy órával a zárás előtt a nyitott pozíció teljesen normális."""
    assert kell_riasztani(240, ["MSTR 207 db"]) is False


def test_pont_a_kuszobon_riaszt():
    assert kell_riasztani(KUSZOB, ["X"]) is True
    assert kell_riasztani(KUSZOB + 1, ["X"]) is False


# ══════════════════════════════════════ zárt piac / nem mérhető
def test_zart_piacon_ez_az_or_hallgat():
    """Zárt piacon a `zaras_elotti_helyzet` None-t ad — arra külön őr van
    (app.py: ELMULASZTOTT NAPVÉGI ZÁRÁS), itt nem duplikálunk riasztást."""
    assert kell_riasztani(None, ["MSTR 207 db"]) is False


def test_broker_hiba_eseten_nem_riaszt_vaktaban():
    """Lekérdezési hiba -> (None, []) -> nincs hamis riasztás. A bróker
    elérhetetlenségét a felügyelő 2. pontja külön jelzi."""
    assert kell_riasztani(None, []) is False


def test_kikapcsolhato():
    assert kell_riasztani(5, ["MSTR 207 db"], kuszob=0) is False


# ══════════════════════════════════════ a küszöb értelmes nagyságrendje
def test_a_kuszob_ad_idot_a_beavatkozasra():
    """Elég korán szól, hogy legyen mit tenni, de nem a nap közepén."""
    assert 10 <= KUSZOB <= 45


def test_a_kuszob_a_bot_sajat_ablaka_UTAN_szolal_meg():
    """A bot napvégi zárási ablaka 25 perc. Az őr 20 percnél szól — vagyis
    MÁR AZUTÁN, hogy a botnak lett volna 5 perce magától zárni. Így az őr
    nem a normál működésre riaszt, hanem arra, hogy az elmaradt."""
    BOT_ABLAK = 25
    assert KUSZOB < BOT_ABLAK
