#!/usr/bin/env python3
# run_tests.py
# A teszt-készlet futtatása. Ha telepítve van a pytest, azt használja;
# ha NINCS, egy beépített mini-futtatóval akkor is lefuttatja a teszteket.
#
#   python run_tests.py            # minden teszt
#   python run_tests.py strategy   # csak a nevében 'strategy'-t tartalmazó fájlok

import contextlib
import re
import os
import sys
import traceback

GYOKER = os.path.dirname(os.path.abspath(__file__))
TESZT_MAPPA = os.path.join(GYOKER, "tests")


# ======================================================================
#  MINI PYTEST-HELYETTESÍTŐ (csak a projektben használt funkciókra)
# ======================================================================
class Skip(Exception):
    pass


class Approx:
    def __init__(self, vart, rel=1e-6, abs_=1e-12):
        self.vart, self.rel, self.abs_ = vart, rel, abs_

    def __eq__(self, mas):
        try:
            return abs(mas - self.vart) <= max(self.abs_, self.rel * abs(self.vart))
        except TypeError:
            return False

    def __repr__(self):
        return f"approx({self.vart})"


class _Mark:
    @staticmethod
    def parametrize(argnames, argvalues):
        nevek = [n.strip() for n in argnames.split(",")]

        def dekorator(fn):
            esetek = getattr(fn, "_parametrize", [])
            esetek.append((nevek, list(argvalues)))
            fn._parametrize = esetek
            return fn
        return dekorator


def _fixture(fn=None, **kw):
    """@pytest.fixture — az autouse=True jelölést is megjegyzi."""
    def jelol(f):
        f._fixture = True
        f._autouse = bool(kw.get("autouse", False))
        return f
    return jelol(fn) if fn else jelol


@contextlib.contextmanager
def _raises(kivetel, match=None):
    """pytest.raises — a várt kivétel hiánya bukás."""
    try:
        yield
    except kivetel as e:
        assert match is None or re.search(match, str(e)), f"nem illeszkedik: {e}"
    else:
        raise AssertionError(f"nem keletkezett kivétel: {kivetel}")


def _keszits_pytest_modult():
    import types
    m = types.ModuleType("pytest")
    m.fixture = _fixture
    m.mark = _Mark
    m.approx = lambda v, rel=1e-6, abs=1e-12: Approx(v, rel, abs)
    m.skip = lambda uzenet="": (_ for _ in ()).throw(Skip(uzenet))
    m.Skip = Skip
    m.raises = _raises
    return m


class MonkeyPatch:
    def __init__(self):
        self._visszaallitas = []

    def setattr(self, cel, nev, ertek):
        regi = getattr(cel, nev)
        self._visszaallitas.append((cel, nev, regi))
        setattr(cel, nev, ertek)

    def undo(self):
        for cel, nev, regi in reversed(self._visszaallitas):
            setattr(cel, nev, regi)
        self._visszaallitas.clear()


def _beepitett_fixtures(tmp_gyoker, index):
    import pathlib
    tmp = pathlib.Path(tmp_gyoker) / f"t{index}"
    tmp.mkdir(parents=True, exist_ok=True)
    return {"tmp_path": tmp, "monkeypatch": MonkeyPatch()}


def _fixture_ertek(nev, regiszter, kesz, beepitett, takaritok=None):
    """Fixture érték előállítása. A yield-es (generátor) fixture-öket is kezeli:
    a yield utáni takarító rész a teszt UTÁN fut le."""
    import inspect
    if nev in kesz:
        return kesz[nev]
    if nev in beepitett:
        kesz[nev] = beepitett[nev]
        return kesz[nev]
    if nev not in regiszter:
        raise LookupError(f"ismeretlen fixture: {nev}")
    fn = regiszter[nev]
    argok = {p: _fixture_ertek(p, regiszter, kesz, beepitett, takaritok)
             for p in inspect.signature(fn).parameters}
    if inspect.isgeneratorfunction(fn):
        gen = fn(**argok)
        ertek = next(gen)
        if takaritok is not None:
            takaritok.append(gen)
    else:
        ertek = fn(**argok)
    kesz[nev] = ertek
    return ertek


def mini_futtato(minta=None):
    import importlib.util
    import inspect
    import tempfile

    sys.modules["pytest"] = _keszits_pytest_modult()
    if GYOKER not in sys.path:
        sys.path.insert(0, GYOKER)

    fajlok = sorted(f for f in os.listdir(TESZT_MAPPA)
                    if f.startswith("test_") and f.endswith(".py")
                    and (minta is None or minta in f))
    if not fajlok:
        print("Nem találtam teszt-fájlt.")
        return 1

    # conftest betöltése (fixture-ök)
    regiszter = {}
    conftest_ut = os.path.join(TESZT_MAPPA, "conftest.py")
    if os.path.exists(conftest_ut):
        spec = importlib.util.spec_from_file_location("conftest", conftest_ut)
        conftest = importlib.util.module_from_spec(spec)
        sys.modules["conftest"] = conftest
        spec.loader.exec_module(conftest)
        for nev, obj in vars(conftest).items():
            if callable(obj) and getattr(obj, "_fixture", False):
                regiszter[nev] = obj

    sikeres = bukott = kihagyott = 0
    hibak = []
    tmp_gyoker = tempfile.mkdtemp(prefix="bot_tesztek_")
    eset_index = 0

    for fajl in fajlok:
        spec = importlib.util.spec_from_file_location(fajl[:-3], os.path.join(TESZT_MAPPA, fajl))
        modul = importlib.util.module_from_spec(spec)
        sys.modules[fajl[:-3]] = modul
        try:
            spec.loader.exec_module(modul)
        except Exception:
            print(f"\n[BETÖLTÉSI HIBA] {fajl}")
            traceback.print_exc()
            bukott += 1
            continue

        helyi = dict(regiszter)
        for nev, obj in vars(modul).items():
            if callable(obj) and getattr(obj, "_fixture", False):
                helyi[nev] = obj

        print(f"\n{fajl}")
        for nev, fn in sorted(vars(modul).items()):
            if not (nev.startswith("test_") and inspect.isfunction(fn)):
                continue
            param_esetek = getattr(fn, "_parametrize", None)
            futtatasok = []
            if param_esetek:
                nevek, ertekek = param_esetek[0]
                for ertek in ertekek:
                    csomag = dict(zip(nevek, ertek)) if len(nevek) > 1 else {nevek[0]: ertek}
                    futtatasok.append(csomag)
            else:
                futtatasok.append({})

            for param in futtatasok:
                eset_index += 1
                beepitett = _beepitett_fixtures(tmp_gyoker, eset_index)
                kesz, takaritok = {}, []
                cimke = f"  {nev}" + (f"[{list(param.values())}]" if param else "")
                try:
                    # AUTOUSE fixture-ök: kérés nélkül is lefutnak minden teszt előtt
                    # (pl. cache-törlés — enélkül a tesztek egymás állapotát látják)
                    for anev, afn in helyi.items():
                        if getattr(afn, "_autouse", False):
                            _fixture_ertek(anev, helyi, kesz, beepitett, takaritok)
                    argok = dict(param)
                    for p in inspect.signature(fn).parameters:
                        if p not in argok:
                            argok[p] = _fixture_ertek(p, helyi, kesz, beepitett, takaritok)
                    fn(**argok)
                    sikeres += 1
                    print(f"  ✔ {cimke.strip()}")
                except Skip as e:
                    kihagyott += 1
                    print(f"  ~ {cimke.strip()} (kihagyva: {e})")
                except Exception:
                    bukott += 1
                    print(f"  ✘ {cimke.strip()}")
                    hibak.append((fajl, cimke.strip(), traceback.format_exc()))
                finally:
                    # yield-es fixture-ök takarító része (a yield utáni kód)
                    for gen in reversed(takaritok):
                        try:
                            next(gen)
                        except StopIteration:
                            pass
                        except Exception:
                            pass
                    mp = beepitett.get("monkeypatch")
                    if mp:
                        mp.undo()

    print("\n" + "=" * 64)
    print(f"  EREDMÉNY: {sikeres} sikeres, {bukott} bukott, {kihagyott} kihagyott")
    print("=" * 64)
    for fajl, cimke, tb in hibak:
        print(f"\n--- {fajl} :: {cimke} ---\n{tb}")
    return 0 if bukott == 0 else 1


def main():
    minta = sys.argv[1] if len(sys.argv) > 1 else None
    try:
        import pytest  # noqa: F401
        import subprocess
        cel = TESZT_MAPPA if minta is None else os.path.join(TESZT_MAPPA, f"test_{minta}.py")
        print("pytest észlelve — azzal futtatom.\n")
        return subprocess.call([sys.executable, "-m", "pytest", cel, "-v"])
    except ImportError:
        print("pytest nincs telepítve — beépített mini-futtató használata.")
        print("(Teljes élményhez: pip install pytest)\n")
        return mini_futtato(minta)


if __name__ == "__main__":
    sys.exit(main())
