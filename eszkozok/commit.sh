#!/usr/bin/env bash
# Gyors commit + push egy paranccsal.
# Használat a MINGW64 terminálban:
#   ./eszkozok/commit.sh "az üzenet amit írni akarsz"
# Ha nem adsz üzenetet, egy időbélyeges alapértelmezettet használ.

set -e
cd "$(dirname "$0")/.."

# beragadt lock automatikus takarítása (ha nincs futó git-folyamat)
if [ -f .git/index.lock ] && ! pgrep -x git >/dev/null 2>&1; then
  rm -f .git/index.lock
  echo "  (beragadt index.lock törölve)"
fi

UZENET="${1:-frissítés $(date '+%Y-%m-%d %H:%M')}"

git add .

# ha nincs mit commitolni, ne dobjon hibát
if git diff --cached --quiet; then
  echo "  Nincs változás, amit commitolni kellene."
  exit 0
fi

# biztonsági fék: ha valamiért a .env mégis staged lenne, ÁLLJ MEG
if git diff --cached --name-only | grep -qE "(^|/)\.env$"; then
  echo "  ⚠ FIGYELEM: a .env staged állapotban van — MEGÁLLOK."
  echo "    Ellenőrizd a .gitignore-t, ne told fel a kulcsaidat!"
  exit 1
fi

git commit -m "$UZENET"
git push
echo "  ✔ Feltöltve: $UZENET"
