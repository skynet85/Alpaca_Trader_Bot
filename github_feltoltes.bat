@echo off
chcp 65001 >nul
REM ============================================================
REM  Feltöltés a NYILVÁNOS GitHub-tárolóba (Windows).
REM  Használat: dupla kattintás erre a fájlra.
REM  1. az új .gitignore szerint frissíti a követett fájlokat
REM     (a kimaradó fájlok a gépeden MEGMARADNAK)
REM  2. biztonsági ellenőrzés: .env, logs, venv, csv/xlsx nem mehet fel
REM  3. csak megerősítés után commitol és pushol
REM ============================================================
cd /d "%~dp0"

where git >nul 2>nul
if errorlevel 1 (
  echo.
  echo  [HIBA] A git nincs telepitve vagy nem talalhato.
  echo  Telepitsd innen: https://git-scm.com/download/win  ^(alapbeallitasok jok^)
  echo  majd futtasd ujra ezt a fajlt.
  echo.
  pause
  exit /b 1
)

if exist ".git\index.lock" del /q ".git\index.lock" >nul 2>nul

echo.
echo == 1/3  Kovetes frissitese az uj .gitignore szerint
git rm -r --cached . -q
if errorlevel 1 goto hiba
git add .
if errorlevel 1 goto hiba

echo == 2/3  Biztonsagi ellenorzes
git diff --cached --name-only --diff-filter=AM > "%TEMP%\gh_feltolt.txt"
findstr /R /I /C:"^\.env$" /C:"/\.env$" /C:"^logs/" /C:"venv/" /C:"\.csv$" /C:"\.xlsx$" /C:"\.pkl$" /C:"\.db$" "%TEMP%\gh_feltolt.txt" > "%TEMP%\gh_tilos.txt"
for %%A in ("%TEMP%\gh_tilos.txt") do if %%~zA GTR 0 (
  echo.
  echo  [STOP] Ezek NEM kerulhetnek fel:
  type "%TEMP%\gh_tilos.txt"
  git reset -q
  echo.
  pause
  exit /b 1
)
git ls-files --error-unmatch .env >nul 2>nul
if not errorlevel 1 (
  echo  [STOP] A .env kovetett fajl - megallok.
  git reset -q
  pause
  exit /b 1
)
echo   OK - nincs kulcs, naplo vagy eredmenyfajl a feltoltendok kozott.

echo == 3/3  Valtozasok
git status --short
echo.
set /p VALASZ="Mehet a commit es a push? (i/n) "
if /I not "%VALASZ%"=="i" (
  echo   Megszakitva. A valtozasok staged allapotban maradtak ^(git reset-tel visszavonhato^).
  pause
  exit /b 0
)

set UZENET=Frissites %date%
set /p UZENET="Rovid leiras (Enter = Frissites datummal): "
git diff --cached --quiet
if not errorlevel 1 (
  echo   Nincs uj valtozas, csak push.
  goto push
)
git commit -m "%UZENET%"
if errorlevel 1 goto hiba
:push
git push
if errorlevel 1 goto hiba
echo.
echo   KESZ - feltoltve: https://github.com/skynet85/Alpaca_Trader_Bot
echo.
pause
exit /b 0

:hiba
echo.
echo  [HIBA] Valami nem sikerult - masold be a fenti uzenetet a chatbe.
echo.
pause
exit /b 1
