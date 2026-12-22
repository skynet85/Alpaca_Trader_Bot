#!/usr/bin/env bash
# Egyszeri előkészítés a NYILVÁNOS GitHub-feltöltéshez (Git Bash / MINGW64).
# Használat:   ./eszkozok/github_feltoltes.sh
#
# Mit csinál:
#   1. az új .gitignore szerint kiveszi a követésből a már nem kívánt fájlokat
#      (backtest-eredmények, xlsx, oktatóanyag) — a GÉPEDEN MEGMARADNAK;
#   2. biztonsági ellenőrzés: .env, logs/, venv, csv/xlsx NEM lehet a feltöltendők között;
#   3. megmutatja a változásokat, és csak megerősítés után commitol + pushol.

set -e
cd "$(dirname "$0")/.."

if [ -f .git/index.lock ] && ! pgrep -x git >/dev/null 2>&1; then
  rm -f .git/index.lock
fi

echo "== 1/3  Követés frissítése az új .gitignore szerint"
git rm -r --cached . -q
git add .

echo "== 2/3  Biztonsági ellenőrzés"
TILOS=$(git diff --cached --name-only --diff-filter=AM | grep -E '(^|/)\.env$|^logs/|venv/|\.csv$|\.xlsx$|\.pkl$|\.db$' || true)
if [ -n "$TILOS" ]; then
  echo "  ⚠ Ezek NEM kerülhetnek fel — MEGÁLLOK:"
  echo "$TILOS"
  git reset -q
  exit 1
fi
if git ls-files --error-unmatch .env >/dev/null 2>&1; then
  echo "  ⚠ A .env követett fájl — MEGÁLLOK."; git reset -q; exit 1
fi
echo "  ✔ Nincs kulcs, napló vagy eredményfájl a feltöltendők között."

echo "== 3/3  Változások"
git status --short | head -60
echo "  ... összesen: $(git status --short | wc -l) változás"
echo
read -r -p "Mehet a commit és a push? (i/n) " VALASZ
if [ "$VALASZ" != "i" ]; then
  echo "  Megszakítva. A változások staged állapotban maradtak (git reset-tel visszavonható)."
  exit 0
fi

git commit -m "Nyilvános kiadás előkészítése: README, LICENSE, .env.example, .gitignore; 14:00 ET belépési ablak; blackout-öröklés tőkeáttételes ETF-ekre"
git push
echo "  ✔ Feltöltve."
