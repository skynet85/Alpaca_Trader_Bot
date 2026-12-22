# tests/test_elmulasztott_napvegi_zaras.py
"""AZ ELMULASZTOTT NAPVÉGI ZÁRÁS ÁRA — a 2026-09-16/17-i valós esetből.

MI TÖRTÉNT:
    09-16 21:05:31  MSTR short 207 db @ 124,80 (a fill-árhoz horgonyzott stop: 127,35)
    09-16 21:11     az utolsó naplóbejegyzés; a napvégi zárás NEM futott le
    09-17 16:41:24  a stop teljesült — de 130,90-en, a NYITÁS UTÁN
                    (a REST-rekonciláció pótolta a naplóban, a stream lemaradt róla)

A SZÁMLA:
    tervezett kockázat   $527   (a tőke ~1%-a, 2xATR stop-távolság)
    valós veszteség    $1 263   = a terv 2,4-szerese
    ebből a gap ára      $736   (3,55 $/db = 2,8x ATR csúszás a stopon TÚL)

A stop NEM hibázott. A stop megbízás csak akkor aktiválódik, ha a piac eléri a
szintet — nyitáskor viszont már 130,90 volt az első kereskedhető ár. Pontosan ezért
létezik egyáltalán a napvégi zárás.

A KÉT OK, amit a vizsgálat feltárt:
  1. A zárási ablak alapértéke 10 PERC volt. A napvégi zárásnak egyetlen
     21:50–22:00 közötti ablaka volt lefutni. Ha az a tíz perc kimaradt
     (böngészőfül, újraindítás, elhúzódó ciklus), NEM VOLT MÁSODIK ESÉLY.
  2. Senki nem szólt. A `felugyelo.py` csak akkor nézi az őrizetlen pozíciókat,
     ha a BOT ÁLL. Ha a bot FUT, de elmulasztotta a zárást, nem volt riasztás —
     pedig ez a rosszabb eset: azt hiszed, minden rendben.
"""

import pytest


# ══════════════════════════════════════════ 1. a gap ára (a motiváció)
def test_a_gap_atugrotta_a_stopot():
    """A mért eset: a fill a stopon TÚL, 2,8x ATR-rel."""
    stop, fill, atr = 127.34588571428571, 130.90, 1.2729428571428554
    assert fill > stop, "a fill a stop rossz oldalán van"
    assert 2.7 < (fill - stop) / atr < 2.9


def test_a_valos_veszteseg_a_terv_tobbszorose():
    qty, be, fill, atr, sl = 207, 124.80, 130.90, 1.2729428571428554, 2.0
    terv = sl * atr * qty
    valos = (fill - be) * qty
    assert 526 < terv < 528, f"tervezett kockázat ~$527, kapott: {terv:.2f}"
    assert 1262 < valos < 1264, f"valós veszteség ~$1 263, kapott: {valos:.2f}"
    assert 2.35 < valos / terv < 2.45, "a tervezett kockázat ~2,4-szerese"


def test_napkozbeni_stop_a_tervet_hozta_volna():
    """Kontroll: ha a stop napközben fog, pontosan a tervezett kockázat jön ki.
    Ez mutatja, hogy nem a kockázatkezelés hibázott, hanem a zárás maradt el."""
    qty, be, atr, sl = 207, 124.80, 1.2729428571428554, 2.0
    stop = be + sl * atr
    assert 526 < (stop - be) * qty < 528


# ══════════════════════════════════════════ 2. az ablak szélessége
ABLAK_REGI = 10
ABLAK_UJ = 25


def eod_esedekes(hatra_perc, ablak):
    return 0 <= hatra_perc <= ablak


def test_regi_ablak_tul_szuk_volt():
    """A régi 10 perces ablak: 21:50–22:00. Egyetlen kihagyott ciklus = éjszakára
    ragadt pozíció."""
    assert eod_esedekes(20, ABLAK_REGI) is False       # 21:40-kor még nem zárt volna
    assert eod_esedekes(9, ABLAK_REGI) is True


def test_uj_ablak_tobb_esely():
    """25 perces ablakkal a botnak ~15 ciklusa van a zárásra 3-4 helyett."""
    assert eod_esedekes(20, ABLAK_UJ) is True
    assert eod_esedekes(24, ABLAK_UJ) is True
    assert eod_esedekes(26, ABLAK_UJ) is False, "a kereskedési napot ne rövidítsük túlzottan"


def test_az_ablak_ertelmes_nagysagrendu():
    assert 15 <= ABLAK_UJ <= 45, "elég széles a megbízhatósághoz, elég szűk hogy ne vesszen nap"


# ══════════════════════════════════════════ 3. ISMÉTLŐDŐ próbálkozás
def zaras_ciklus(poziciok, hatra_perc, ablak, sikeres_zaras=True):
    """Az app.py EOD-blokkjának reprodukciója: nincs 'már lefutott' kapcsoló,
    ezért az ablakon belül MINDEN ciklus újrapróbálja, amíg van pozíció."""
    if not eod_esedekes(hatra_perc, ablak) or not poziciok:
        return list(poziciok)
    return [] if sikeres_zaras else list(poziciok)


def test_az_ablakon_belul_minden_ciklus_ujraprobal():
    """KRITIKUS: ha az első kísérlet elbukik (hálózat), a következő ciklus újra megy."""
    poz = ["MSTR"]
    poz = zaras_ciklus(poz, 24, ABLAK_UJ, sikeres_zaras=False)
    assert poz == ["MSTR"], "elbukott — a pozíció marad"
    poz = zaras_ciklus(poz, 22, ABLAK_UJ, sikeres_zaras=False)
    assert poz == ["MSTR"]
    poz = zaras_ciklus(poz, 20, ABLAK_UJ, sikeres_zaras=True)
    assert poz == [], "a harmadik kísérlet sikerült"


def test_ablakon_kivul_nem_zar():
    assert zaras_ciklus(["MSTR"], 60, ABLAK_UJ) == ["MSTR"]


def test_zaras_utan_nincs_mit_zarni():
    assert zaras_ciklus([], 5, ABLAK_UJ) == []


# ══════════════════════════════════════════ 4. az elmulasztott zárás RIASZTÁSA
def elmulasztott_zaras_riasztas(piac, poziciok, is_crypto=lambda s: "/" in s):
    """Az app.py őrének reprodukciója. Visszaad: a bent ragadt szimbólumok."""
    zart = bool(piac.get("elerheto")) and not piac.get("nyitva")
    if not zart:
        return []
    return [s for s in poziciok if not is_crypto(s)]


NYITVA = {"elerheto": True, "nyitva": True}
ZARVA = {"elerheto": True, "nyitva": False}
ISMERETLEN = {"elerheto": False, "nyitva": False}


def test_zart_piac_nyitott_pozicio_RIASZT():
    """A 2026-09-16-i éjszaka: ezt kellett volna jeleznie valakinek."""
    assert elmulasztott_zaras_riasztas(ZARVA, ["MSTR"]) == ["MSTR"]


def test_nyitott_piacon_nincs_riasztas():
    """Napközben a nyitott pozíció teljesen normális."""
    assert elmulasztott_zaras_riasztas(NYITVA, ["MSTR"]) == []


def test_kripto_nem_szamit_bent_ragadtnak():
    """A kriptó 24/7 megy — rá nem vonatkozik a napvégi zárás."""
    assert elmulasztott_zaras_riasztas(ZARVA, ["BTC/USD"]) == []
    assert elmulasztott_zaras_riasztas(ZARVA, ["BTC/USD", "MSTR"]) == ["MSTR"]


def test_ismeretlen_piacallapotnal_nem_riaszt():
    """Ha nem tudjuk, nyitva van-e (API-hiba), ne áraszjuk el hamis riasztással —
    a zárási ablak fail-closed ága (test_zaras.py) már kezeli azt az esetet."""
    assert elmulasztott_zaras_riasztas(ISMERETLEN, ["MSTR"]) == []


def test_nincs_pozicio_nincs_riasztas():
    assert elmulasztott_zaras_riasztas(ZARVA, []) == []


def test_tobb_bent_ragadt_poziciot_mind_jelez():
    assert elmulasztott_zaras_riasztas(ZARVA, ["MSTR", "AAPL", "SPY"]) == ["MSTR", "AAPL", "SPY"]
