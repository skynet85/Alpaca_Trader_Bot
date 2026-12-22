# orders.py
# MEGBÍZÁS-KEZELÉS — a stop-védelem logikája, TESZTELHETŐ formában.
#
# MIÉRT KÜLÖN MODUL: ez a kódbázis legkritikusabb biztonsági logikája (van-e
# stop a nyitott pozíción?), és korábban az app.py-ban ült — egy Streamlit
# scriptben, amit teszt nem tud importálni. Így éveken át futhatott volna
# hibásan anélkül, hogy bármi jelezze. 2026-07-22-én ez meg is történt:
#
#   1. A megbízás-keresés az ELSŐ találatnál kilépett. Az OPEN lekérdezés a
#      take-profit LIMIT lábat adta vissza, ezért a "held" státuszú STOP lábat
#      kereső második lekérdezés sosem futott le.
#   2. Emiatt a trailing stop némán kimaradt — a naplóban NULLA stop-módosítás
#      volt, miközben a QQQ elérte a +1R-t és a breakevennek húznia kellett volna.
#   3. A felület a MENTETT állapotból mutatott stopot, ami a brókernél nem
#      létezett: hamis biztonságérzet nyitott piacon.
#
# Itt nincs UI és nincs globális kliens: minden függvény vagy tiszta, vagy
# a klienst PARAMÉTERKÉNT kapja -> unit-tesztelhető hamis brókerrel.

LEZART_STATUSZOK = {"filled", "canceled", "expired", "rejected",
                    "replaced", "done_for_day"}


class PozicioTerkep(dict):
    """{symbol: pozíció} + `hiba` jelző.

    MIÉRT (2026-12-22, kódellenőrzés): hálózati hibánál a lekérdezés korábban sima
    ÜRES dictet adott, ami megkülönböztethetetlen a "nincs nyitott pozíció" esettől.
    Következmény: a pozíció-limit és a duplikáció-őr kinyílt, a takarítás törölte a
    valódi pozíciók állapotát (belépési ATR, szélsőérték), a felület pedig azt írta,
    hogy az app biztonságosan leállítható. Az "üres" és a "nem tudom" két külön dolog.
    """
    hiba = False


def poziciok_lekerese(trading_client):
    """A nyitott pozíciók. Hiba esetén ÜRES térkép, `hiba=True` jelöléssel."""
    try:
        return PozicioTerkep({p.symbol: p for p in trading_client.get_all_positions()})
    except Exception:
        t = PozicioTerkep()
        t.hiba = True
        return t


def _mezo(o, *nevek, alap=None):
    for n in nevek:
        ertek = getattr(o, n, None)
        if ertek is not None:
            return ertek
    return alap


def _szoveg(ertek):
    """'OrderType.STOP' / OrderType.STOP -> 'stop'"""
    return str(ertek or "").lower().split(".")[-1]


def elo_megbizasok(trading_client, keresesek):
    """
    A megadott lekérdezések EGYESÍTETT, élő találatai (lezártak nélkül).

    KRITIKUS: MINDEN lekérdezést lefuttatunk. Nem szabad az első találatnál
    kilépni — a bracket stop-lába gyakran "held" státuszban áll, és csak a
    tágabb (ALL) lekérdezésben jelenik meg. Pontosan ez a korai kilépés
    rejtette el a stopot.
    """
    talalt, latott = [], set()
    for keres in keresesek:
        try:
            valasz = trading_client.get_orders(keres)
        except Exception:
            continue
        for o in valasz or []:
            # a bracket-lábak lehetnek beágyazva a szülő alatt
            for x in [o] + list(getattr(o, "legs", None) or []):
                azon = str(getattr(x, "id", id(x)))
                if azon in latott:
                    continue
                latott.add(azon)
                if _szoveg(getattr(x, "status", "")) in LEZART_STATUSZOK:
                    continue
                talalt.append(x)
    return talalt


def valassz_stop(megbizasok):
    """A listából a STOP megbízás (stop_price-szal). Nincs -> None."""
    for o in megbizasok or []:
        tipus = _szoveg(_mezo(o, "order_type", "type"))
        if "stop" in tipus and _mezo(o, "stop_price") is not None:
            return o
    return None


def megbizas_leiras(o):
    """Emberi olvasatú sor egy megbízásról — diagnosztikához."""
    tipus = _szoveg(_mezo(o, "order_type", "type", alap="?"))
    allapot = _szoveg(_mezo(o, "status", alap="?"))
    oldal = _szoveg(_mezo(o, "side", alap="?"))
    ar = _mezo(o, "stop_price", "limit_price", alap="—")
    return f"{tipus} · {oldal} · {allapot} · ár {ar}"


def stop_ellenorzes(qty, jelenlegi_ar, stop_ar):
    """
    Beküldhető-e ez a stop? (ok, indok)

    A stopnak a pozícióval ELLENTÉTES oldalon, a VESZTESÉG irányában kell
    lennie. Rossz oldalra tett stop azonnal kiütné a pozíciót — vagyis a
    "védelem" maga zárná be a trade-et piaci áron.
    """
    try:
        qty = float(qty)
        jelenlegi_ar = float(jelenlegi_ar)
        stop_ar = float(stop_ar or 0)
    except (TypeError, ValueError):
        return False, "érvénytelen számérték"

    if qty == 0:
        return False, "nincs pozíció"
    if stop_ar <= 0:
        return False, "érvénytelen stop szint"
    if jelenlegi_ar <= 0:
        return False, "nincs érvényes jelenlegi ár"
    if qty > 0 and stop_ar >= jelenlegi_ar:
        return False, (f"a stop ({stop_ar}) nem lehet a jelenlegi ár "
                       f"({jelenlegi_ar:.4f}) felett long pozíción")
    if qty < 0 and stop_ar <= jelenlegi_ar:
        return False, (f"a stop ({stop_ar}) nem lehet a jelenlegi ár "
                       f"({jelenlegi_ar:.4f}) alatt short pozíción")
    return True, ""


def stop_parameterek(symbol, qty, stop_ar, crypto=False):
    """
    A pótló stop megbízás paraméterei (a kérelem-objektumot a hívó építi meg,
    hogy ez a modul ne függjön az alpaca csomagtól).

    Visszaad: dict(symbol, qty, oldal, stop_price, time_in_force)
      oldal: 'sell' long pozícióra, 'buy' shortra
      time_in_force: MINDIG GTC (2026-08-26 óta).
        Korábban részvényre DAY volt — de ha az app a napvégi zárás előtt áll le,
        a DAY stop éjfélkor lejár, és a pozíció védtelenül marad reggelig
        (a TSLA short pont így maradt stop nélkül éjszakára). A pótolt stop
        célja a VÉDELEM — annak túl kell élnie az éjszakát is.
    """
    from strategy import tickre_kerekit
    qty = float(qty)
    return {
        "symbol": symbol,
        "qty": abs(qty),
        "oldal": "sell" if qty > 0 else "buy",
        "stop_price": tickre_kerekit(stop_ar, crypto=crypto),
        "time_in_force": "gtc",
    }
