# tests/test_statikus_ellenorzes.py
"""STATIKUS ELLENŐRZÉSEK — olyan hibaosztályok, amiket teszt nem fog meg.

Ezek a hibák nem logikaiak, hanem NÉVKEZELÉSIEK: a Python vidáman lefordítja
őket, és csak futás közben, adott állapotban robbannak. Mindkettőt elkövettük:

1) MODULNÉV-ÁRNYÉKOLÁS (2026-07-22)
   app.py: `pl, pl_pct = float(p.unrealized_pl), ...`
   A `pl` az `import pipeline as pl` aliasa volt. A Streamlit fentről lefelé
   futtatja a scriptet, tehát ez a sor a MODULT írta felül egy float-tal.
   A következő elemzésnél: 'float' object has no attribute 'Parameterek'.
   Alattomos: csak akkor sül el, ha VAN nyitott pozíció (különben a ciklus
   nem éri el ezt a sort) — így a tesztek és az üres portfólió elrejtették.

2) HASZNÁLAT DEFINÍCIÓ ELŐTT
   `name 'guard_megj' is not defined` és `name 'jelolt' is not defined` —
   mindkétszer azért, mert a változó a felhasználása ALATT képződött.
"""

import ast
import pathlib

MODULOK = sorted(p for p in pathlib.Path(__file__).resolve().parent.parent.glob("*.py"))


def kotott_nevek(target):
    """Egy értékadás cél-oldalán MELYIK neveket kötjük újra?

    FONTOS: csak a közvetlen névkötés számít. Az `st.session_state[k] = v`
    (Subscript) és az `obj.attr = v` (Attribute) NEM írja felül az `st` nevet —
    ezeket ki kell hagyni, különben a jelzés használhatatlanul zajos lesz.
    """
    if isinstance(target, ast.Name):
        return [target]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for e in target.elts for n in kotott_nevek(e)]
    if isinstance(target, ast.Starred):
        return kotott_nevek(target.value)
    return []


def importalt_nevek(fa):
    nevek = set()
    for n in ast.walk(fa):
        if isinstance(n, ast.Import):
            for a in n.names:
                nevek.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                nevek.add(a.asname or a.name)
    return nevek


def test_nincs_modulnev_arnyekolas():
    """Egyetlen értékadás sem írhat felül egy importált modulnevet."""
    talalatok = []
    for f in MODULOK:
        fa = ast.parse(f.read_text(encoding="utf-8"))
        importalt = importalt_nevek(fa)
        for n in ast.walk(fa):
            if isinstance(n, ast.Assign):
                celok = n.targets
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.AugAssign, ast.withitem)):
                celok = [getattr(n, "target", None) or getattr(n, "optional_vars", None)]
            else:
                continue
            for c in celok:
                if c is None:
                    continue
                for nev in kotott_nevek(c):
                    if nev.id in importalt:
                        talalatok.append(f"{f.name}:{nev.lineno} — '{nev.id}' "
                                         f"felülírja az azonos nevű importot")
    assert not talalatok, "modulnév-árnyékolás:\n  " + "\n  ".join(talalatok)


def test_a_kritikus_aliasok_elkulonulnek():
    """A rövid modul-aliasok (pl, cr, ex) különösen ütközésveszélyesek:
    kézenfekvő változónevek is egyben (pl = profit/loss!). Ez a teszt
    kifejezetten rájuk őrködik minden modulban."""
    veszelyes = {"pl", "cr", "ex", "st", "pd", "np", "binfo", "notif", "pstate"}
    talalatok = []
    for f in MODULOK:
        fa = ast.parse(f.read_text(encoding="utf-8"))
        importalt = importalt_nevek(fa) & veszelyes
        if not importalt:
            continue
        for n in ast.walk(fa):
            celok = n.targets if isinstance(n, ast.Assign) else (
                [n.target] if isinstance(n, (ast.For, ast.AsyncFor, ast.AugAssign)) else [])
            for c in celok:
                for nev in kotott_nevek(c):
                    if nev.id in importalt:
                        talalatok.append(f"{f.name}:{nev.lineno} — '{nev.id}'")
    assert not talalatok, ("rövid modul-alias felülírva:\n  " + "\n  ".join(talalatok))


def test_minden_modul_forditodik():
    for f in MODULOK:
        try:
            ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError as e:
            raise AssertionError(f"{f.name}: szintaktikai hiba a {e.lineno}. sorban — {e.msg}")


# --------------------------------------------------- használat definíció előtt
# A hatókör számít. Egy függvény TÖRZSE csak híváskor fut, tehát a benne lévő
# nevekre nem áll a "modulszinten már léteznie kell" szabály — ezekbe nem
# szabad belenézni. Ugyanígy a comprehension saját scope-ot nyit.
BEAGYAZOTT_SCOPE = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
COMPREHENSION = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)


def modulszintu_hivatkozasok(node, helyi=frozenset()):
    """Azok a Name-Load hivatkozások, amik TÉNYLEG modulszinten értékelődnek ki."""
    if isinstance(node, BEAGYAZOTT_SCOPE):
        return []
    if isinstance(node, COMPREHENSION):
        helyi = set(helyi)
        for gen in node.generators:
            for nev in kotott_nevek(gen.target):
                helyi.add(nev.id)
    ki = []
    if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
            and node.id not in helyi):
        ki.append(node)
    for gyerek in ast.iter_child_nodes(node):
        ki += modulszintu_hivatkozasok(gyerek, helyi)
    return ki


def osszes_kotes(node):
    """Minden név, ami az adott részfában képződik (megengedően: a beágyazott
    scope-ok kötéseit is beleértve — a cél a téves riasztás elkerülése)."""
    nevek = set()
    for n in ast.walk(node):
        celok = []
        if isinstance(n, ast.Assign):
            celok = n.targets
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.AugAssign, ast.AnnAssign)):
            celok = [n.target]
        elif isinstance(n, ast.NamedExpr):          # walrus
            celok = [n.target]
        elif isinstance(n, ast.comprehension):
            celok = [n.target]
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            celok = [n.optional_vars]
        for c in celok:
            nevek.update(x.id for x in kotott_nevek(c))
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            nevek.add(n.name)
        if isinstance(n, ast.ExceptHandler) and n.name:
            nevek.add(n.name)
        if isinstance(n, ast.Import):
            for a in n.names:
                nevek.add(a.asname or a.name.split(".")[0])
        if isinstance(n, ast.ImportFrom):
            for a in n.names:
                nevek.add(a.asname or a.name)
    return nevek


def fejlec_es_testek(n):
    """Egy összetett utasítás FEJLÉCE (ami azonnal kiértékelődik) és a TÖRZSEI.

    Ez a bontás a lényeg: egy `if` blokkon BELÜL a 441. sor értékadása
    megelőzi a 443. sor használatát. Ha az egész `if`-et egyben néznénk,
    tévesen hibát jeleznénk (pontosan ez történt az első változatban).
    """
    if isinstance(n, ast.If):
        return [n.test], [n.body, n.orelse]
    if isinstance(n, (ast.For, ast.AsyncFor)):
        return [n.iter], [n.body, n.orelse]
    if isinstance(n, ast.While):
        return [n.test], [n.body, n.orelse]
    if isinstance(n, (ast.With, ast.AsyncWith)):
        return [i.context_expr for i in n.items], [n.body]
    if isinstance(n, ast.Try):
        testek = [n.body] + [h.body for h in n.handlers] + [n.orelse, n.finalbody]
        return [], testek
    return [n], []


def fejlec_kotesek(n):
    """A fejlécben képződő nevek (for-ciklusváltozó, `with ... as x`,
    `except ... as e`) — ezek a törzs FUTÁSA ELŐTT már léteznek."""
    nevek = set()
    if isinstance(n, (ast.For, ast.AsyncFor)):
        nevek.update(x.id for x in kotott_nevek(n.target))
    if isinstance(n, (ast.With, ast.AsyncWith)):
        for i in n.items:
            if i.optional_vars is not None:
                nevek.update(x.id for x in kotott_nevek(i.optional_vars))
    if isinstance(n, ast.Try):
        nevek.update(h.name for h in n.handlers if h.name)
    return nevek


def hasznalat_definicio_elott(forras):
    """A modulszintű használat-definíció-előtt találatok listája."""
    import builtins
    ismert = set(dir(builtins)) | {
        "__name__", "__file__", "__doc__", "__builtins__", "__spec__", "__package__"}
    talalatok = []

    def blokk(utasitasok):
        for n in utasitasok:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                ismert.add(n.name)
                continue
            fejlec, testek = fejlec_es_testek(n)
            for resz in fejlec:
                for h in modulszintu_hivatkozasok(resz):
                    if h.id not in ismert:
                        talalatok.append((h.lineno, h.id))
            ismert.update(fejlec_kotesek(n))
            for test in testek:
                blokk(test)                      # SORRENDBEN, a törzsön belül is
            ismert.update(osszes_kotes(n))

    blokk(ast.parse(forras).body)
    return talalatok


def test_nincs_hasznalat_definicio_elott_modulszinten():
    """Modulszintű kód nem hivatkozhat olyan névre, ami csak KÉSŐBB képződik.

    Ez adta a 'name guard_megj is not defined' és a 'name jelolt is not defined'
    hibákat: a változó a felhasználása ALATT volt definiálva. A Streamlit fentről
    lefelé futtatja a scriptet, így ez azonnal megállítja az elemzést.
    """
    talalatok = []
    for f in MODULOK:
        for sor, nev in hasznalat_definicio_elott(f.read_text(encoding="utf-8")):
            talalatok.append(f"{f.name}:{sor} — '{nev}' használat definíció előtt")
    assert not talalatok, "használat definíció előtt:\n  " + "\n  ".join(talalatok)


# ------------------------------------- nem létező név FÜGGVÉNYEN BELÜL
# A fenti ellenőrzés csak MODULSZINTEN néz. Ez a rész a függvénytörzseket
# vizsgálja: hivatkozik-e a kód olyan névre, ami sehol sincs (nem paraméter,
# nem lokális, nem globális, nem import, nem beépített)?
#
# VALÓS HIBA (2026-07-22): az execution.limit_ar törzsébe bekerült egy
# `is_crypto(symbol)` hívás, miközben a `symbol` nem volt paramétere:
#     NameError: name 'symbol' is not defined
# A modulszintű ellenőrző ezt nem látta, mert szándékosan kihagyja a
# függvénytörzseket. A tesztek sem fogták meg, mert az adott ág (limit
# belépés élő quote-tal) csak élesben futott le.
#
# Ez az ellenőrzés a NÉV LÉTEZÉSÉT nézi, nem a sorrendet — a függvényen belül
# a Python amúgy is scope-szintű névkezelést használ, így a sorrend-vizsgálat
# csak téves riasztásokat adna.

def _parameter_nevek(fn):
    a = fn.args
    nevek = {x.arg for x in list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs)}
    if a.vararg:
        nevek.add(a.vararg.arg)
    if a.kwarg:
        nevek.add(a.kwarg.arg)
    return nevek


def _sajat_scope(body):
    """(kötések, hivatkozások) egy scope SAJÁT törzsében — a beágyazott
    scope-ok belsejébe nem lépünk be (azok külön névtérrel bírnak)."""
    kot, hiv = set(), []

    def jar(n):
        if isinstance(n, BEAGYAZOTT_SCOPE):
            if not isinstance(n, ast.Lambda):
                kot.add(n.name)               # a def/class NEVE itt kötődik
            return                            # de a törzse külön scope
        if isinstance(n, ast.Name):
            if isinstance(n.ctx, (ast.Store, ast.Del)):
                kot.add(n.id)
            else:
                hiv.append(n)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            kot.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            kot.update(n.names)
        elif isinstance(n, ast.Import):
            for a in n.names:
                kot.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                kot.add(a.asname or a.name)
        for c in ast.iter_child_nodes(n):
            jar(c)

    for s in body:
        jar(s)
    return kot, hiv


def _kozvetlen_scopeok(body):
    """A törzsben KÖZVETLENÜL benne lévő beágyazott scope-ok (nem lépünk át
    másik scope határán — azt majd a rekurzió következő szintje kezeli)."""
    ki = []

    def jar(n):
        for c in ast.iter_child_nodes(n):
            if isinstance(c, BEAGYAZOTT_SCOPE):
                ki.append(c)
            else:
                jar(c)

    for s in body:
        if isinstance(s, BEAGYAZOTT_SCOPE):
            ki.append(s)
        else:
            jar(s)
    return ki


def nem_letezo_nevek(forras, fajl="<forras>"):
    """Függvényeken belüli, sehol nem definiált nevek listája."""
    import builtins
    fa = ast.parse(forras)
    # `from x import *` mellett nem tudjuk, mi került be — ilyenkor kihagyjuk
    for n in ast.walk(fa):
        if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
            return []

    modul_kot, _ = _sajat_scope(fa.body)
    alap = (set(dir(builtins)) | modul_kot |
            {"__name__", "__file__", "__doc__", "__builtins__",
             "__spec__", "__package__", "__class__"})
    talalatok = []

    def scope(node, kulso):
        body = [node.body] if isinstance(node, ast.Lambda) else node.body
        p = (_parameter_nevek(node)
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
             else set())
        kot, hiv = _sajat_scope(body)
        ismert = kulso | p | kot                 # a closure LÁTJA a külsőt
        nev = getattr(node, "name", "<lambda>")
        for h in hiv:
            if h.id not in ismert:
                talalatok.append(f"{fajl}:{h.lineno} — {nev}() hivatkozik a nem "
                                 f"létező '{h.id}' névre")
        for gyerek in _kozvetlen_scopeok(body):
            scope(gyerek, ismert)                # a belső scope örökli a külsőt

    for gyerek in _kozvetlen_scopeok(fa.body):
        scope(gyerek, alap)
    return talalatok


def test_nincs_nem_letezo_nev_fuggvenyekben():
    """Egyetlen függvény sem hivatkozhat sehol nem definiált névre.

    Ezt a hibát a `limit_ar`-ban követtük el: `symbol`-re hivatkozott, mielőtt
    paraméterré tettük volna. Élesben NameError, a tesztek nem fogták meg.
    """
    talalatok = []
    for f in MODULOK:
        talalatok += nem_letezo_nevek(f.read_text(encoding="utf-8"), f.name)
    assert not talalatok, "nem létező név:\n  " + "\n  ".join(talalatok)


def test_a_nevellenorzo_fogja_a_valos_hibat():
    """ÖNTESZT a valós hibamintán, és a fontosabb téves riasztásokra."""
    rossz = ("def limit_ar(quote, dontes, mod='mid'):\n"
             "    return round(1.0, ar_tizedesek(1.0, crypto=is_crypto(symbol)))\n")
    assert any("'symbol'" in t for t in nem_letezo_nevek(rossz)), \
        "az ellenőrző nem vette észre a limit_ar valós hibáját"

    jo = ("def limit_ar(quote, dontes, mod='mid', symbol=None):\n"
          "    return round(1.0, 2) if symbol else 0.0\n")
    assert not nem_letezo_nevek(jo), "téves riasztás a javított változatra"

    # closure: a belső függvény LÁTJA a külső paramétereit (run_tests.py mintája)
    closure = ("def parametrize(argnames, argvalues):\n"
               "    nevek = argnames.split(',')\n"
               "    def dekorator(fn):\n"
               "        fn._p = (nevek, list(argvalues))\n"
               "        return fn\n"
               "    return dekorator\n")
    assert not nem_letezo_nevek(closure), "closure-t tévesen hibásnak jelölt"

    # globális, import, beépített, comprehension, except-as nem riaszthat
    egyeb = ("import math\n"
             "KONSTANS = 3\n"
             "def f(xs):\n"
             "    ys = [x * KONSTANS for x in xs]\n"
             "    try:\n"
             "        return math.sqrt(len(ys))\n"
             "    except ValueError as e:\n"
             "        return str(e)\n")
    assert not nem_letezo_nevek(egyeb), "téves riasztás tiszta kódra"


def test_az_ellenorzo_tenyleg_fog_hibat():
    """ÖNTESZT. Egy ellenőrzés, ami sosem jelez, hamis biztonságot ad —
    ezért a valós hibamintán is bizonyítjuk, hogy működik."""
    rossz = "import streamlit as st\nst.write(guard_megj)\nguard_megj = 'kesz'\n"
    talalatok = hasznalat_definicio_elott(rossz)
    assert any(nev == "guard_megj" for _, nev in talalatok), \
        "az ellenőrző nem vette észre a valós hibamintát"

    jo = "import streamlit as st\nguard_megj = 'kesz'\nst.write(guard_megj)\n"
    assert not hasznalat_definicio_elott(jo), "téves riasztás a helyes sorrendre"

    # és nem riaszt beépítettre, comprehension-változóra, függvény-lokálisra
    tiszta = ("xs = [s.strip() for s in ['a','b']]\n"
              "def f(_kov):\n    return len(_kov) + int('1')\n"
              "n = len(xs)\n")
    assert not hasznalat_definicio_elott(tiszta), "téves riasztás tiszta kódra"

    # blokkon BELÜLI helyes sorrend (ez volt a hamis riasztás forrása)
    blokkos = ("import streamlit as st\n"
               "if True:\n"
               "    _kov = 5\n"
               "    st.write(_kov)\n"
               "try:\n"
               "    x = 1\n"
               "except Exception as e:\n"
               "    st.write(e)\n"
               "with open('f') as fh:\n"
               "    st.write(fh)\n"
               "for i in range(3):\n"
               "    st.write(i)\n")
    assert not hasznalat_definicio_elott(blokkos), \
        "téves riasztás blokkon belüli helyes sorrendre"

    # de a blokkon belüli FORDÍTOTT sorrendet továbbra is elkapja
    blokkos_rossz = ("import streamlit as st\n"
                     "if True:\n"
                     "    st.write(_kov)\n"
                     "    _kov = 5\n")
    assert any(nev == "_kov" for _, nev in hasznalat_definicio_elott(blokkos_rossz)), \
        "a blokkon belüli használat-definíció-előtt átcsúszott"


# ---------------------------------------------- FÁJLNÉV árnyékol telepített CSOMAGOT
# VALÓS HIBA (2026-07-25): a felügyelő fájl 'watchdog.py' néven készült. A
# `watchdog` egy valódi PyPI csomag, amit a Streamlit használ; a mappában lévő
# watchdog.py árnyékolta, és a Streamlit `from watchdog import events` hívása
# ImportError-ral elszállt — a teljes app nem indult el.
#
# Ez MÁS hibaosztály, mint a fájlon belüli árnyékolás: itt a FÁJLNÉV ütközik egy
# telepített csomaggal. A projekt gyökér a sys.path-on van, tehát a helyi fájl nyer.
VESZELYES_CSOMAGNEVEK = {
    "watchdog", "streamlit", "pandas", "numpy", "requests", "alpaca", "openai",
    "click", "tornado", "pytz", "dateutil", "urllib3", "certifi", "pyarrow",
    "attr", "attrs", "packaging", "tzdata", "validators", "toml", "blinker",
    "cachetools", "git", "protobuf", "rich", "pillow", "PIL", "altair", "pydeck",
    "queue", "token", "types", "test", "email", "string", "select", "socket",
    "ssl", "json", "logging", "http", "html", "csv", "abc", "io", "os", "sys",
}


def test_nincs_fajlnev_ami_csomagot_arnyekol():
    """A projekt egyetlen .py fájlneve sem ütközhet ismert telepített csomaggal.

    Ezek a fájlok a sys.path-on lévő gyökérben vannak, tehát bármelyik külső
    könyvtár (streamlit, alpaca, pandas…) `import X`-e a HELYI fájlt találná meg.
    """
    gyoker = pathlib.Path(__file__).resolve().parent.parent
    utkozok = []
    for f in gyoker.glob("*.py"):
        if f.stem in VESZELYES_CSOMAGNEVEK:
            utkozok.append(f"{f.name} — a '{f.stem}' egy telepített csomag neve is")
    assert not utkozok, ("fájlnév árnyékol telepített csomagot:\n  " +
                         "\n  ".join(utkozok) +
                         "\n  (nevezd át, pl. bot_<név>.py vagy magyar név)")


def test_a_csomagnev_ellenor_fogja_a_watchdogot():
    """ÖNTESZT: a valós hibamintát (watchdog.py) el kell kapnia."""
    assert "watchdog" in VESZELYES_CSOMAGNEVEK
    assert "felugyelo" not in VESZELYES_CSOMAGNEVEK   # a helyes név átmegy
