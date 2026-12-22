# parok.py
# PAIRS / STAT-ARB — pár-univerzum + a spread-matematika (numpy, nincs statsmodels).
#
# ELV: a párokat NEM adatbányászattal keressük (500 pár közül a "szignifikánsat"
# kiválasztani maga a túlillesztés — sokból véletlenül is kointegrál pár). Helyette
# GAZDASÁGILAG ROKON, likvid párokból indulunk — ahol a reverziónak oka van
# (ugyanaz a szektor/kitettség). A walk-forward ezután dönti el, tartja-e magát.
#
# A stratégia: a pár spreadje (logA − béta·logB) átlaghoz húz. Ha a spread túl
# magas (z nagy) -> short spread; túl alacsony -> long spread; kilépés reverziónál.
# Dollár-semleges (long egyik, short másik) -> STRUKTURÁLISAN alacsony drawdown.

import _utvonal  # noqa: F401  (a projekt gyökere kerül a keresési útra)
import numpy as np

# Gazdaságilag rokon, likvid párok (azonos szektor / kitettség).
PAROK = [
    ("KO", "PEP"),      # üdítők
    ("XOM", "CVX"),     # olajmajorok
    ("HD", "LOW"),      # barkács-kiskereskedelem
    ("V", "MA"),        # kártyahálózatok
    ("MSFT", "AAPL"),   # mega-tech
    ("GOOGL", "META"),  # hirdetés-tech
    ("JPM", "BAC"),     # nagybankok
    ("WMT", "TGT"),     # nagyáruház
    ("UPS", "FDX"),     # logisztika
    ("GLD", "GDX"),     # arany vs aranybányász
    ("QQQ", "SPY"),     # indexek
    ("SPY", "IVV"),     # majdnem azonos S&P ETF-ek
]


def hedge_ratio(a, b):
    """OLS béta: a ≈ alpha + béta·b. numpy-val, statsmodels nélkül.
    (Itt jellemzően log-árakat adunk át.)"""
    a = np.asarray(a, float); b = np.asarray(b, float)
    bc = b - b.mean()
    var = (bc * bc).sum()
    return float((bc * (a - a.mean())).sum() / var) if var > 0 else 1.0


def spread_z(spread, ablak):
    """Az UTOLSÓ pont z-score-ja a gördülő ablakból. (spread: np.array)"""
    w = np.asarray(spread[-ablak:], float)
    sd = w.std()
    return (spread[-1] - w.mean()) / sd if sd > 0 else 0.0


def felezesi_ido(spread):
    """OU mean-reversion félidő: Δs = λ·s_{t-1} + c. Kisebb = gyorsabb reverzió.
    Ha λ >= 0 (nincs reverzió), None-t ad — ez rossz jel a párra."""
    s = np.asarray(spread, float)
    if len(s) < 20:
        return None
    ds = np.diff(s)
    lag = s[:-1]
    lc = lag - lag.mean()
    var = (lc * lc).sum()
    if var <= 0:
        return None
    lam = (lc * (ds - ds.mean())).sum() / var
    return float(-np.log(2) / lam) if lam < 0 else None


def korrelacio(a, b):
    """Log-hozamok korrelációja — durva előszűrő a pár rokonságára."""
    ra = np.diff(np.log(np.asarray(a, float)))
    rb = np.diff(np.log(np.asarray(b, float)))
    if len(ra) < 3 or ra.std() == 0 or rb.std() == 0:
        return 0.0
    return float(np.corrcoef(ra, rb)[0, 1])
