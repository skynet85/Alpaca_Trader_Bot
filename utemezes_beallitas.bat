@echo off
rem ======================================================================
rem  utemezes_beallitas.bat - a bot napi automatikus inditasa
rem
rem  Letrehoz egy "KereskedoBot" nevu feladatot a Windows Feladatutemezoben:
rem  hetkoznap 14:15-kor (helyi ido) elinditja a bot_inditas.bat-ot.
rem  14:15 azert, mert evente 3-4 heten at (oraatallitas) a tozsde mar
rem  14:30-kor nyit; a runner a nyitasig varakozik, zaras utan kilep.
rem
rem  EGYSZER kell lefuttatni (dupla kattintas). Torles: utemezes_torles.bat
rem  A gepnek 14:15-kor bekapcsolva, a felhasznalonak bejelentkezve kell lennie.
rem ======================================================================
setlocal
set MAPPA=%~dp0

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$a = New-ScheduledTaskAction -Execute '%MAPPA%bot_inditas.bat';" ^
  "$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At '14:15';" ^
  "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 11);" ^
  "Register-ScheduledTask -TaskName 'KereskedoBot' -Action $a -Trigger $t -Settings $s -Force | Out-Null;" ^
  "if ($?) { exit 0 } else { exit 1 }"

if errorlevel 1 (
  echo A PowerShell-es beallitas nem sikerult, probalkozas a schtasks paranccsal ...
  schtasks /Create /TN "KereskedoBot" /TR "\"%MAPPA%bot_inditas.bat\"" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 14:15 /F
)

echo.
schtasks /Query /TN "KereskedoBot"
echo.
echo Ha fent latszik a KereskedoBot feladat, a beallitas kesz.
echo A bot_inditas.bat-ban az ELES=0 (proba) / ELES=1 (eles) sor donti el az uzemmodot.
pause
endlocal
