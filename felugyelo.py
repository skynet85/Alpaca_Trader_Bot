# felugyelo.py
# FÜGGETLEN FELÜGYELŐ — külön folyamatként figyeli, hogy a kereskedő bot él-e.
#
# FIGYELEM: a fájl NEM lehet 'watchdog.py'! A `watchdog` egy valódi PyPI csomag,
# amit a Streamlit használ a fájlfigyeléshez. Egy watchdog.py a mappában
# árnyékolná, és a Streamlit `from watchdog import events` hívása elszállna.
#
# MIÉRT KÜLÖN FOLYAMAT: ha a bot összeomlik vagy elfagy, egy beépített
# figyelő vele együtt halna meg. Ez a szkript KÜLÖN fut, és a bot által írt
# szívdobbanás-fájlt (logs/heartbeat.json) figyeli. Ha az "elavul", vagy a
# bróker nem elérhető, Telegramon riaszt — akkor is, ha a bot már nem fut.
#
# HASZNÁLAT (külön terminálban, a bot mellett):
#   python felugyelo.py
#   python felugyelo.py --max-kor 300 --gyakorisag 60      # finomhangolás
#   python felugyelo.py --no-broker                         # bróker-ellenőrzés nélkül
#
# LEÁLLÍTÁS: Ctrl+C. Ha a botot szándékosan állítod le, a felügyelőt is állítsd
# le, különben riaszt, hogy a bot nem frissít (ami ilyenkor helyes is).

import argparse
import time
from datetime import datetime, timezone

import heartbeat
import notifications as notif


def broker_elerheto():
    """Független bróker-ellenőrzés: a felügyelő SAJÁT maga kérdezi le a számlát,
    nem a bot heartbeat-jére hagyatkozik. Így akkor is lát, ha a bot áll."""
    try:
        from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
        from alpaca.trading.client import TradingClient
        TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY,
                      paper=True).get_account()
        return True
    except Exception:
        return False


def orzetlen_poziciok():
    """ÁLLÓ BOT + NYITOTT POZÍCIÓ észlelése — közvetlenül a brókertől.

    MIÉRT (2026-08-26): az appot a napvégi zárás előtt állították le. A TSLA short
    nyitva maradt éjszakára, a DAY stop lejárt, és SENKI nem szólt — a felügyelő
    csak azt nézte, él-e a bot, azt nem, hogy MARADT-E UTÁNA őrizetlen pozíció.

    Visszaad: (pozíciók_listája, stop_nélküliek_listája) — hiba esetén ([], []).
    """
    try:
        from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
        from alpaca.trading.client import TradingClient
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        tc = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)
        pozik = tc.get_all_positions()
        if not pozik:
            return [], []
        nyitott_megbizasok = tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))
        stoppos = {getattr(o, "symbol", None) for o in nyitott_megbizasok
                   if "stop" in str(getattr(o, "type", getattr(o, "order_type", ""))).lower()}
        osszes = [f"{p.symbol} {p.qty} db" for p in pozik]
        vedtelen = [f"{p.symbol} {p.qty} db" for p in pozik if p.symbol not in stoppos]
        return osszes, vedtelen
    except Exception:
        return [], []


def zaras_elotti_helyzet():
    """ZÁRÁS ELŐTTI FIGYELMEZTETÉS — a felügyelő SAJÁT bróker-lekérdezéséből.

    MIÉRT EZ A LEGFONTOSABB ŐR (2026-09-23-i napló-átvizsgálás):
    A teljes napló 56 pozíció-zárásából a napvégi automatika MINDÖSSZE 4-szer
    futott le (2026-08-11 és 08-19, mindkétszer 21:50-kor). A többi 52 zárás:
    37 kézi, 11 profit-védő, 4 kill switch. Vagyis a napvégi biztonságot a
    GYAKORLATBAN a kézi zárás adja.

    Öt éjszakán maradt bent pozíció (07-21, 07-28, 08-12, 08-26, 09-16) — ez a
    kereskedési napok ~12%-a. A 09-16-i MSTR short ára: a tervezett $527 helyett
    $1 263 veszteség, mert a nyitás átgapelt a stopon.

    A meglévő 'őrizetlen pozíció' ellenőrzés CSAK akkor néz körül, ha a bot ÁLL.
    2026-09-16-án viszont a bot FUTOTT (friss szívdobbanás), csak épp nem zárt.
    Erre a helyzetre eddig SEMMI nem figyelt.

    Ez az őr külön folyamatban fut, nem függ a böngészőtől és a Streamlit
    ciklusától — és időben szól, hogy legyen mit tenni. SEMMIT nem kereskedik:
    csak riaszt. A zárás marad emberi vagy a bot döntése.

    Visszaad: (hatra_perc, pozíciók) vagy (None, []), ha nincs teendő.
    """
    try:
        from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
        from alpaca.trading.client import TradingClient
        tc = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)
        ora = tc.get_clock()
        if not getattr(ora, "is_open", False):
            return None, []                       # zárva: erre külön őr van
        hatra = (ora.next_close - ora.timestamp).total_seconds() / 60.0
        pozik = [p for p in tc.get_all_positions() if "/" not in str(p.symbol)]
        if not pozik:
            return hatra, []                      # nincs mit zárni — ez a jó eset
        return hatra, [f"{p.symbol} {p.qty} db" for p in pozik]
    except Exception:
        return None, []


def piac_nyitva_most():
    """Nyitva van-e MOST a tőzsde? True / False, vagy None, ha nem tudható
    (hálózati hiba) — bizonytalan adatra nem riasztunk."""
    try:
        from config import ALPACA_API_KEY, ALPACA_SECRET_KEY
        from alpaca.trading.client import TradingClient
        tc = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)
        return bool(getattr(tc.get_clock(), "is_open", False))
    except Exception:
        return None


def nem_fut_riasztas(adat, piac_nyitva):
    """ÜTEMEZETT FUTÁS ŐRE: nyitott piacon a botnak futnia kell.

    A szándékos leállás (statusz == 'leáll') a szívdobbanás-őrt elnémítja — ez
    este helyes, de ha másnap az ütemezett indulás ELMARAD (kikapcsolt gép, hibás
    feladat, a runner indulás előtt elhasal), a tegnapi 'leáll' miatt SENKI nem
    szólna. Ez az őr ezt az esetet fogja meg. Tiszta függvény — tesztelhető.
    Visszaad: (cím, üzenet) vagy None.
    """
    if piac_nyitva is not True:
        return None
    if adat is not None and adat.get("statusz") != "leáll":
        return None                    # fut (vagy elavult — azt a szívdobbanás-őr jelzi)
    return ("⚠️ A PIAC NYITVA, DE A BOT NEM FUT",
            "A tőzsde nyitva van, de nincs futó bot (az utolsó állapot: leállt / nincs "
            "életjel). Az ütemezett indulás elmaradhatott — indítsd el a botot "
            "(bot_inditas.bat), ha kereskedni szeretnél.")


def riaszt(cim, uzenet):
    print(f"  🔔 RIASZTÁS: {cim} — {uzenet}")
    try:
        notif.ertesit(cim, uzenet)          # Telegram + e-mail (ha be van állítva)
    except Exception as e:
        print(f"     (az értesítés küldése nem sikerült: {e})")


def main():
    # Windows: fájlba/régi konzolra írva az emojis kiírás UnicodeEncodeError-t dobna.
    import sys
    for _folyam in (sys.stdout, sys.stderr):
        try:
            _folyam.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="Kereskedő bot watchdog (független felügyelő).")
    p.add_argument("--max-kor", type=int, default=300,
                   help="ennyi mp után tekinti elavultnak a szívdobbanást (alap: 300)")
    p.add_argument("--gyakorisag", type=int, default=60,
                   help="ilyen gyakran ellenőriz, mp (alap: 60)")
    p.add_argument("--cooldown", type=int, default=1800,
                   help="ugyanazt a hibát legfeljebb ennyi mp-enként jelzi újra (alap: 1800)")
    p.add_argument("--no-broker", action="store_true", help="a bróker-ellenőrzés kihagyása")
    p.add_argument("--zaras-figyelmeztetes", type=int, default=20,
                   dest="zaras_figyelmeztetes",
                   help="ennyi perccel a tőzsdezárás előtt riaszt, ha még van nyitott "
                        "részvény-pozíció (0 = kikapcsolva). A bot állapotától FÜGGETLEN: "
                        "akkor is szól, ha a bot fut, csak épp nem zár.")
    p.add_argument("--riaszt-ha-nem-fut", action="store_true", dest="riaszt_ha_nem_fut",
                   help="ütemezett futáshoz: riaszt, ha a tőzsde nyitva van, de a bot nem fut "
                        "(pl. elmaradt az ütemezett indulás)")
    p.add_argument("--max-futas-ora", type=float, default=0.0, dest="max_futas_ora",
                   help="ütemezett futáshoz: ennyi óra után a felügyelő kilép (0 = soha), "
                        "hogy a másnapi indítás ne halmozzon példányokat")
    args = p.parse_args()

    print("=" * 60)
    print("  WATCHDOG elindult — a kereskedő botot figyeli")
    print(f"  szívdobbanás max. kora: {args.max_kor}s · ellenőrzés: {args.gyakorisag}s-enként")
    print("  (Ctrl+C a leállításhoz. Ha a botot leállítod, ezt is állítsd le.)")
    print("=" * 60)
    riaszt("🟢 Watchdog elindult", "A kereskedő bot felügyelete aktív.")

    # állapot: melyik hibát mikor jeleztük utoljára (a spam ellen)
    utolso_riasztas = {}          # {hiba_kulcs: monotonic_ido}
    aktiv_hibak = set()           # amik éppen fennállnak (a helyreállás-üzenethez)

    def kell_riasztani(kulcs):
        t = utolso_riasztas.get(kulcs)
        return t is None or (time.monotonic() - t) >= args.cooldown

    indulas = time.monotonic()
    while True:
        if args.max_futas_ora and (time.monotonic() - indulas) > args.max_futas_ora * 3600:
            print(f"  Watchdog: elérte a {args.max_futas_ora:g} órás futási korlátot — kilép.")
            break
        try:
            problemak = {}        # kulcs -> (cím, üzenet)

            # 1. SZÍVDOBBANÁS FRISSESSÉGE
            adat = heartbeat.olvas()
            kor = heartbeat.kor_masodperc()
            if adat is None or kor is None:
                problemak["nincs_hb"] = ("⚠️ Nincs életjel a bottól",
                                         "Nem található szívdobbanás. Fut egyáltalán a bot?")
            elif adat.get("statusz") == "leáll":
                pass              # szándékos leállás — nem riasztunk
            elif kor > args.max_kor:
                perc = kor / 60
                problemak["elavult_hb"] = (
                    "⚠️ A BOT NEM FRISSÍT",
                    f"Az utolsó életjel {perc:.1f} perce volt (limit {args.max_kor/60:.0f} perc). "
                    f"A bot elfagyhatott vagy összeomlott — ellenőrizd!")
            elif not adat.get("broker_ok", True):
                problemak["hb_broker"] = ("⚠️ A bot jelzi: bróker hiba",
                                          "A bot fut, de a legutóbbi ciklusban nem érte el a brókert.")

            # 2. FÜGGETLEN BRÓKER-ELLENŐRZÉS
            if not args.no_broker and not broker_elerheto():
                problemak["broker"] = ("⚠️ A bróker (Alpaca) nem elérhető",
                                       "A felügyelő nem tudott csatlakozni az Alpacához. "
                                       "Hálózat vagy API-kulcs probléma?")

            # 3. ŐRIZETLEN POZÍCIÓ: a bot NEM fut (nincs/elavult a szívdobbanás —
            #    akár szándékos leállásnál is!), de a brókernél pozíció van nyitva.
            #    Ez a 2026-08-26-i eset: az app a napvégi zárás előtt állt le, a
            #    TSLA short éjszakára stop nélkül maradt, és semmi nem riasztott.
            #    A szándékos leállás itt NEM mentség — a pozíció attól még őrizetlen.
            bot_all = ("nincs_hb" in problemak or "elavult_hb" in problemak
                       or (adat is not None and adat.get("statusz") == "leáll"))
            if bot_all and not args.no_broker:
                osszes, vedtelen = orzetlen_poziciok()
                if vedtelen:
                    problemak["orzetlen_vedtelen"] = (
                        "🚨 ŐRIZETLEN, STOP NÉLKÜLI POZÍCIÓ",
                        f"A bot nem fut, és a brókernél STOP NÉLKÜL nyitva: "
                        f"{', '.join(vedtelen)}. Indítsd el a botot (a stop-pótló őr "
                        f"rendezi), vagy zárd kézzel a brókernél!")
                elif osszes:
                    problemak["orzetlen"] = (
                        "⚠️ Őrizetlen pozíció (van stopja)",
                        f"A bot nem fut, de nyitva: {', '.join(osszes)}. A bróker-oldali "
                        f"stop él (GTC), de trailing/EOD-zárás nincs — indítsd újra a botot.")

            # 4. ZÁRÁS ELŐTTI FIGYELMEZTETÉS — akkor is, ha a bot FUT.
            #    A 3. pont csak álló botnál néz körül; 2026-09-16-án viszont a bot
            #    futott, csak nem zárt. Ez az őr független a bot állapotától.
            if not args.no_broker and args.zaras_figyelmeztetes:
                hatra, bent = zaras_elotti_helyzet()
                if hatra is not None and bent and hatra <= args.zaras_figyelmeztetes:
                    problemak["zaras_elott"] = (
                        "🌙 ZÁRÁS ELŐTT — MÉG VAN NYITOTT POZÍCIÓ",
                        f"{hatra:.0f} perc a tőzsdezárásig, és nyitva: {', '.join(bent)}. "
                        f"Ha ez éjszakára bent marad, a nyitási gap ÁTUGORHATJA a stopot "
                        f"(2026-09-16: a tervezett $527 helyett $1 263 lett a veszteség). "
                        f"Ellenőrizd, hogy a bot zárni fog-e, vagy zárd kézzel.")

            # 5. NYITOTT PIAC, DE A BOT NEM FUT (elmaradt ütemezett indulás)
            if args.riaszt_ha_nem_fut and not args.no_broker:
                _nf = nem_fut_riasztas(adat, piac_nyitva_most())
                if _nf:
                    problemak["nem_fut"] = _nf

            most = datetime.now(timezone.utc).strftime("%H:%M:%S")
            # ÚJ vagy tartós hibák jelzése
            for kulcs, (cim, uz) in problemak.items():
                if kell_riasztani(kulcs):
                    riaszt(cim, uz)
                    utolso_riasztas[kulcs] = time.monotonic()
            # HELYREÁLLÁS: ami korábban fennállt, most nem
            for kulcs in list(aktiv_hibak):
                if kulcs not in problemak:
                    riaszt("✅ Helyreállt", f"A korábbi probléma ({kulcs}) megszűnt.")
                    utolso_riasztas.pop(kulcs, None)
            aktiv_hibak.clear(); aktiv_hibak.update(problemak.keys())

            allapot = "MINDEN RENDBEN" if not problemak else f"{len(problemak)} PROBLÉMA"
            hb_kor = f"{kor:.0f}s" if kor is not None else "nincs"
            print(f"  [{most}] {allapot}  ·  utolsó életjel: {hb_kor}")

        except KeyboardInterrupt:
            print("\n  Watchdog leállítva.")
            break
        except Exception as e:
            print(f"  (felügyelő hiba, folytatom: {e})")

        time.sleep(args.gyakorisag)


if __name__ == "__main__":
    main()
