# A kereskedési stratégia — pontos leírás

> **Megjegyzés (2026-12):** ez a leírás 2026 augusztusi állapotot tükröz. Azóta a fő
> változások: 15 perces gyertyák (nem órás), irány-szavazás 3/3 (2026-11-07),
> jelöltszűrő ATR ≥ az ár 0,45%-a (2026-11-14), új belépés csak NY 10:00–14:00
> (2026-12-19), gyorsjelentés-tiltás öröklése a tőkeáttételes ETF-ekre (2026-12-19).
> Az aktuális összefoglaló a [README](../README.md)-ben, a mérvadó forrás a `strategy.py`.

Automatizált, napon belüli (intraday) trendkövető rendszer amerikai részvényekre.
Bróker és adatforrás: **Alpaca**. Nincs benne előrejelzés vagy gépi tanulás — előre
rögzített szabályok determinisztikus végrehajtása.

Alapelv: **ugyanaz a kód fut élesben, a visszamérésben és a szimulátorban** (egyetlen
közös döntési modul). Ha ez szétcsúszna, a mérés hazudna, és a hangolást a mérésre építjük.

---

## 1. Adat és időkeret

- **Órás gyertyák.** A döntés mindig az utolsó **lezárt** órán alapul.
- A még épülő gyertyát eldobjuk. Enélkül az indikátorok percenként változnának, a
  MACD-keresztezés „villogna", és ugyanarra a jelre többször lépnénk be.
- Előzmény: ~90 nap (az SMA200 és az ATR-percentilis bemelegítéséhez).
- Feed: SIP, ha elérhető; egyébként IEX (ennek következményei a spread-szűrőnél).

## 2. Indikátorok

| Indikátor | Paraméter | Szerep |
|---|---|---|
| SMA | 50, 200 | trend iránya (rövid és nagy idősík) |
| MACD | 12 / 26 / 9 | **belépési trigger** |
| RSI | 14 | túlvettség/túladottság szűrő |
| ATR | 14 | **a rendszer mértékegysége**: stop, cél, méret |
| ADX | 14 (Wilder) | trenderő (iránytalan) |
| Volumen-átlag | 20 | részvétel megerősítése |
| ATR-percentilis | 100 gyertyás rangsor | volatilitás-rezsim |

## 3. Jelöltszűrő — mielőtt bármit elemeznénk

Empirikusan kalibrált küszöbök (30 papír adatából; a jó és rossz csoport között
valódi rés volt):

- gyertyánkénti dollárforgalom **≥ $20M** (ár × volumen)
- **ATR ≤ az ár 4%-a**
- ár **$5 – $2000**
- a brókernél kereskedhető; shortnál shortolható és van kölcsönözhető készlet

Ez a lépés **az elemzés előtt** fut: illikvid mikrocapekre a stratégia gyakran ad magas
pontot, de a spread miatt sosem köthetők meg gazdaságosan.

## 4. Belépés

### 4.1 Trigger
**MACD-keresztezés.** Ha nincs, a rendszer meg sem vizsgálja a többit — azonnal kivárás.
Felfelé keresztezés → vétel-jelölt, lefelé → short-jelölt.

### 4.2 Kemény kapuk (mind kötelező)
Ezek **iránytalan** jelek — nem azt mondják meg, merre, hanem hogy érdemes-e egyáltalán:

- **ADX > 20** — van valódi trend, nem oldalazás
- **ATR-percentilis 0,20 és 0,95 között** — se halott, se pánikpiac
- **volumen > 20-gyertyás átlag** — van mögötte részvétel
- érvényes ATR > 0 (enélkül nincs értelmezhető stop)

Bármelyik bukása → nincs belépés.

### 4.3 Irányos szavazatok (3-ból legalább 2 kell)
- ár a **SMA50** jó oldalán (long: felette / short: alatta)
- ár a **SMA200** jó oldalán
- **RSI < 70** (long) / **RSI > 30** (short)

> **Miért így?** Egy szakmai kritika hívta fel rá a figyelmet: az ADX-nek és az ATR-nek
> nincs előjele, ezért logikusabb szűrőnek, mint „szavazatnak" használni őket.
> Lemértük: a szétválasztás önmagában semmit nem változtat, de az irányos küszöb
> 3/3-ról 2/3-ra lazítása a visszamérésben jobb lett (+6,3% vs +1,15%, PF 1,34 vs 1,09),
> 4-ből 3 walk-forward szakaszban. Cserébe **nagyobb a szórás** — oldalazó piacon rosszabb.
> Ez tudatosan vállalt kompromisszum.
>
> A klasszikus **6/6** mód (mind a hat jel szavaz, mind kell) megmaradt, átkapcsolható.

### 4.4 Kriptó (opcionális ág)
Csak **long**, és csak akkor, ha az ár az **emelkedő** SMA200 felett van. Eső piacon a
long-only kriptó strukturálisan veszít — ezért ott egyszerűen kimarad.

## 5. Pozícióméret

Nem a darabszámot választjuk, hanem a **kockázatot**:

```
kockáztatható  = tőke × 1%
stop-távolság  = 2 × ATR
darabszám      = kockáztatható / stop-távolság
```

Majd levágva:
- **max 25%** kitettség pozíciónként
- a szabad készpénzre
- részvénynél egész darabra
- szorozva a **makró-rezsim** kockázati szorzójával (lásd 8.6)

A kettő közül mindig a **kisebbik** nyer. Így minden kötésen nagyjából ugyanannyit
kockáztatunk, függetlenül attól, hogy $20-os vagy $500-os papírról van szó.

## 6. Bracket megbízás

Belépés + stop + cél **egyszerre**, a brókernél elhelyezve:

- **stop-loss:** belépés ∓ 2 × ATR
- **take-profit:** belépés ± 4 × ATR
- **kockázat/hozam = 1 : 2**

A stop a brókernél él, tehát **kikapcsolt gép mellett is véd**.

Belépés **limit áron** (a spread közepén), nem piacin — így a spread felét megspóroljuk.
Az árszintek tickre kerekülnek (a SEC sub-penny szabálya miatt $1 felett egész cent).

## 7. Kilépés-kezelés

1. **Breakeven-ugrás:** amint a nyereség eléri az **1R**-t (= 2×ATR), a stop a belépési
   árra ugrik. Innentől a trade nem tud veszíteni (a gap-et leszámítva).
2. **Chandelier trailing:** a stop a belépés óta látott szélsőértéktől **3 × ATR**
   távolságra követ. **Csak a nyereség irányába** mozdulhat.
3. **Érvényesség-plafon:** a stopot a piac elfogadható oldalára vágjuk (a bróker
   elutasítaná a túloldalra esőt).
4. **Napvégi zárás:** a zárás előtt ~15 perccel minden pozíció zárul.
   (Overnight tartás beépítve, de **kikapcsolva** — a mérés szerint hatástalan:
   a nyertesek jellemzően napközben elérik a célt.)

## 8. A nyolc kockázati őr

Mindegyik önállóan megállíthatja a belépést, akkor is, ha a jel tökéletes.

| # | Őr | Beállítás |
|---|---|---|
| 1 | **Kereskedési időablak** | NY 10:00–15:30, hétköznap (kriptó: 24/7) |
| 2 | **Spread-szűrő** | spread ≤ az ATR **10%**-a, és ≤ az ár 0,5%-a |
| 3 | **Earnings-blackout** | 24 órával előtte – 12 órával utána |
| 4 | **Korreláció** | csoportonként max 1 pozíció (index, mega-tech, nemesfém, energia, pénzügy, kötvény) |
| 5 | **Napi limitek** | veszteség: 3× trade-kockázat · cél: 4× |
| 6 | **Makró-rezsim (VIX)** | <25 → ×1,0 · 25–35 → ×0,5 · ≥35 → ×0,0 (nincs új pozíció) |
| 7 | **Pozíció-limit** | max 3 párhuzamos, pozíciónként max 25% |
| 8 | **Eszköz-ellenőrzés** | kereskedhető? shortolható? van készlet? |

**A spread-szűrő finomsága:** a quote-ot előbb *hihetőségi* vizsgálat elé tesszük.
Az IEX egyetlen tőzsde könyvét látja, ezért nagy forgalmú papíron irreálisan széles
spreadet mutathat. Csak **hihető mérés vétózhat** — egy műtermék nem blokkolhat
valós kötést. (Illikvid papírnál viszont hiszünk a mérésnek, és blokkolunk.)

## 9. Napi fékek

- **Veszteség-stop:** 3× trade-kockázat elvesztésekor aznap nincs több belépés.
- **Profitcél:** 4× trade-kockázatnál bezsebeli a napot.
- **Profit-védő (give-back stop):** ha a napi eredmény elér egy küszöböt, majd
  visszaesik a **napi csúcs 50%-a** alá, zárja a pozíciókat.
  A küszöb a tőkéből számolódik (trade-kockázat × szorzó), hogy a számla méretével
  együtt skálázódjon. „Folytatás" módban a nap nem áll le: a csúcs újraélesedik,
  és jöhet új belépés.

## 10. Külső adatok

| Forrás | Adat | Szerep |
|---|---|---|
| **FRED** | VIX, 10Y és 2Y hozam | makró-rezsim → kockázati szorzó; inverz hozamgörbe figyelmeztetés |
| **Finnhub** | earnings-naptár | esemény-blackout |
| **Finnhub** | hír-szentiment | kontextus (nem dönt irányt) |

Ha bármelyik nem elérhető, a rendszer **semleges** értékkel fut tovább.
Külső adat soha nem állíthatja meg a kereskedést hibával.

**Fontos:** a belépési jelet **maga az ár** adja. A makró és az earnings **kockázati őr**,
nem iránymutató.

## 11. Rangsorolás

Ha egyszerre több jelölt van, mint szabad hely: rendezés **pontszám**, majd
**pozícióérték** szerint csökkenően, és a szabad helyekre osztjuk ki.

## 12. Ami tudatosan NINCS benne

Ezeket megépítettük, rendesen leteszteltük, és **elvetettük**:

- határidős (futures) intraday stratégiák — walk-forwardon nem tartottak ki
- páros / statisztikai arbitrázs — nincs robusztus él
- LLM-alapú vétóréteg — A/B-ben nem adott mérhető értéket
- **overnight tartás** — hat különböző tartási küszöbön (0R-től 1R-ig), pozíciószám- és
  naplimit-variációkkal újramérve. Összesítve több változat is szebb hozamot mutatott,
  de **egyik sem nyert 2/4-nél több walk-forward szakaszt**, és mindegyiknél az össz-előny
  **78–508%-a egyetlen időszakból** származott. Vagyis nem stabil tulajdonság, hanem egy
  erős trendszakasz lenyomata. *(Módszertani megjegyzés: az első mérésem hibás volt —
  csak ≥1R küszöböt vizsgált, ami gyakorlatilag sosem aktiválódott. Külső átolvasás
  mutatott rá; a javított mérés ugyanerre a döntésre jutott, de már megalapozottan.)*
- ADX-alapú rezsim-váltó — a két modell rosszabbik kombinációja lett
- gyorsabb (kevésbé késleltetett) triggerek — **minden variáns rosszabb**:
  a késleltetés ebben a rendszerben szűrőként működik
- intermarket rezsim-jellemzők — nincs statisztikailag kimutatható jel

## 13. Reális elvárás

Az él **szerény**, és kis mintán mérve bizonytalan. A rendszer fő értéke nem a hozam,
hanem a **fegyelem**: előre ismert kockázat kötésenként, kis drawdown, érzelemmentes
végrehajtás, és az, hogy sosem hajszol vissza egy veszteséget.

A múltbeli teljesítmény nem előrejelzés. Ez a rendszer leírása, **nem befektetési tanács** —
a tőzsdén a tőke elvesztése is lehetséges.
