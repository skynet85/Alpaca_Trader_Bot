# tests/test_esemeny_duplikatum.py
"""A MEGBÍZÁS-ESEMÉNYEK DUPLIKÁLÓDÁSA elleni védelem.

A VALÓS HIBA (2026-08-27 és 08-28): a megbízás-napló sorainak **46%-a** bájt-azonos
duplikátum lett. Két nap alatt minden darabszám és P/L a NAPLÓBAN kétszeresnek
látszott — az IREN short 704 db helyett 1408, a napi eredmény −$33 helyett −$129
(a helyes érték a deduplikált).

FONTOS: a KERESKEDÉS helyes volt. Az `order_id` mindkét soron azonos, tehát a bróker
egyszer hajtotta végre. Ez tisztán NAPLÓZÁSI hiba volt — de pont ezért veszélyes:
az elemzések a naplóból készülnek, és a hibás napló hamis képet ad a rendszerről.

AZ OK: a régi dedup a CSV **utolsó sorát** olvasta vissza. Két feliratkozó
versenyhelyzetbe kerül: mindkettő az (akkor még régi) utolsó sort látja, mindkettő
"nem duplikátum"-ot állapít meg, és mindkettő ír.

A JAVÍTÁS: az eseménykulcsokat MEMÓRIÁBAN tartjuk, egyetlen zár alatt (atomikus),
plusz a közös fájl utolsó ~40 sorát is átnézzük (külön folyamatok ellen).
"""

import pandas as pd
import pytest

import trade_logger as tl
import trade_stream as ts


@pytest.fixture(autouse=True)
def tiszta():
    ts._latott_esemenyek.clear()
    ts._latott_sorrend.clear()
    yield
    ts._latott_esemenyek.clear()
    ts._latott_sorrend.clear()


def _esemeny(**kw):
    alap = {"idopont": "2026-08-28T16:19:52", "esemeny": "partial_fill", "symbol": "IREN",
            "oldal": "sell", "qty": "60.0", "ar": "36.9", "pozicio_qty": "-60.0",
            "order_id": "44506ea5-54f8-40b6-9926-c1d40d67be18", "megjegyzes": "limit"}
    alap.update(kw)
    return alap


# ══════════════════════════════════════════════ memórián belüli dedup
def test_elso_esemeny_atmegy(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    assert ts._duplikatum(_esemeny()) is False


def test_masodik_AZONOS_esemeny_duplikatum(tmp_path, monkeypatch):
    """A 2026-08-28-i valós eset: pontosan ugyanaz az esemény kétszer."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    assert ts._duplikatum(_esemeny()) is False
    assert ts._duplikatum(_esemeny()) is True


def test_valodi_reszteljesulesek_MEGMARADNAK(tmp_path, monkeypatch):
    """KRITIKUS: a valódi, egymás utáni rész-teljesülések NEM eshetnek dedup alá —
    különben az audit-nyom sérülne. Ezek qty/pozicio_qty-ban különböznek."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    assert ts._duplikatum(_esemeny(qty="60.0", pozicio_qty="-60.0")) is False
    assert ts._duplikatum(_esemeny(qty="107.0", pozicio_qty="-167.0")) is False
    assert ts._duplikatum(_esemeny(qty="465.0", pozicio_qty="-632.0")) is False


def test_azonos_qty_de_mas_idopont_nem_duplikatum():
    """Két azonos méretű rész-teljesülés különböző időben valódi esemény."""
    assert ts._duplikatum(_esemeny(idopont="2026-08-28T16:19:52")) is False
    assert ts._duplikatum(_esemeny(idopont="2026-08-28T16:19:54")) is False


def test_mas_megbizas_nem_duplikatum():
    assert ts._duplikatum(_esemeny(order_id="aaa")) is False
    assert ts._duplikatum(_esemeny(order_id="bbb")) is False


def test_memoria_korlat_nem_no_hataron_tul():
    """Hosszú futás alatt sem nőhet korlátlanul a nyilvántartás."""
    for i in range(ts.LATOTT_MAX + 500):
        ts._duplikatum(_esemeny(order_id=f"id-{i}"))
    assert len(ts._latott_esemenyek) <= ts.LATOTT_MAX


# ══════════════════════════════════════════════ folyamatok közti védelem
def test_masik_folyamat_irasat_is_elkapja(tmp_path, monkeypatch):
    """A memória csak a SAJÁT folyamatot védi. Ha egy MÁSIK folyamat már beírta az
    eseményt a közös CSV-be, azt a fájl-ellenőrzésnek kell elkapnia."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    e = _esemeny()
    # "másik folyamat" beírja a sort — a mi memóriánk erről nem tud
    tl._iras("megbizas_esemenyek.csv", ts.ESEMENY_FIELDS, e)
    assert ts._duplikatum(e) is True


def test_fajlban_nem_szereplo_esemeny_atmegy(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    tl._iras("megbizas_esemenyek.csv", ts.ESEMENY_FIELDS, _esemeny(order_id="regi"))
    assert ts._duplikatum(_esemeny(order_id="uj")) is False


# ══════════════════════════════════════════════ visszamenőleges védelem
def test_load_log_kiszuri_a_meglevo_duplikatumokat(tmp_path, monkeypatch):
    """A már keletkezett hibás sorok se torzítsák az elemzéseket."""
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    e = _esemeny()
    for _ in range(2):                       # a hibás állapot reprodukciója
        tl._iras("megbizas_esemenyek.csv", ts.ESEMENY_FIELDS, e)
    assert len(tl.load_log("megbizas_esemenyek.csv", dedup=False)) == 2
    assert len(tl.load_log("megbizas_esemenyek.csv")) == 1


def test_load_log_nem_dob_el_valodi_sorokat(tmp_path, monkeypatch):
    monkeypatch.setattr(tl, "LOG_DIR", str(tmp_path))
    tl._iras("megbizas_esemenyek.csv", ts.ESEMENY_FIELDS, _esemeny(qty="60.0"))
    tl._iras("megbizas_esemenyek.csv", ts.ESEMENY_FIELDS, _esemeny(qty="107.0"))
    assert len(tl.load_log("megbizas_esemenyek.csv")) == 2
