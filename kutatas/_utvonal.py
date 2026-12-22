# kutatas/_utvonal.py
# A kutatási scriptek a gyökérben lévő közös modulokat használják (strategy, backtest,
# assets...). Ezt importálva a projekt gyökere felkerül a keresési útra, így bárhonnan
# futtathatók:  python kutatas/backtest_portfolio.py

import os
import sys

GYOKER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if GYOKER not in sys.path:
    sys.path.insert(1, GYOKER)
