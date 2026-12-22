@echo off
rem ======================================================================
rem  bot_inditas.bat - a kereskedo bot inditasa BONGESZO NELKUL (runner.py)
rem
rem  Kezzel is indithato (dupla kattintas), es a Feladatutemezo is ezt hivja
rem  (lasd utemezes_beallitas.bat). A tozsdezaras utan a runner magatol kilep.
rem ======================================================================
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

rem ----------------------------- BEALLITASOK ----------------------------
rem ELES=0 : PROBA (dry-run) - csak jelez, megbizast NEM kuld, a brokernel
rem          semmit nem modosit, es kulon naploba ir: logs\dryrun
rem ELES=1 : ELES (papir-szamla) - megbizasokat kuld, poziciot kezel es zar
set ELES=0

rem Fix termekek (ugyanaz, amit az appban hasznalsz) + a screener darabszama
set SYMBOLS=QQQ SPY AAPL MSFT NVDA AMZN META GOOGL TSLA AMD
set SCREENER=20

rem LLM-veto: uresen KI. Bekapcsolas: set LLM=--llm  (fusson hozza az LM Studio)
set LLM=
rem ----------------------------------------------------------------------

rem Ugyanaz a Python, amivel az appot inditod (py). Ha nincs, a projekt venv-je.
set PY=py
where py >nul 2>nul
if errorlevel 1 set PY=venv\Scripts\python.exe

if not exist logs mkdir logs

set MOD=
if "%ELES%"=="1" set MOD=--live

rem A felugyelo csak ELES modban indul innen (probanal az appot figyeli a sajatod).
if "%ELES%"=="1" start "Bot felugyelo" /min cmd /c "%PY% felugyelo.py --riaszt-ha-nem-fut --max-futas-ora 9.5"

set PROBA=0
:ujra
echo.
echo [%date% %time%] Runner indul (ELES=%ELES%) ...
%PY% runner.py %MOD% --symbols %SYMBOLS% --screener %SCREENER% --timeframe 15min --profit-folytatas --leallas-zaras-utan --max-futas-ora 9 %LLM% 2>> logs\runner_hiba.log
set KOD=%ERRORLEVEL%

rem 0 = rendes leallas (tozsdezaras / Ctrl+C), 3 = mar fut egy masik eles bot
if "%KOD%"=="0" goto vege
if "%KOD%"=="3" goto vege

set /a PROBA+=1
if %PROBA% GEQ 5 goto feladta
echo [%date% %time%] A runner hibaval allt le (kod %KOD%). Ujrainditas 60 mp mulva (%PROBA%/5). Reszletek: logs\runner_hiba.log
ping -n 61 127.0.0.1 >nul
goto ujra

:feladta
echo [%date% %time%] A runner 5 probalkozas utan sem indult el. Nezd meg: logs\runner_hiba.log es logs\hibak.csv

:vege
echo [%date% %time%] Kesz (kilepesi kod: %KOD%).
endlocal
