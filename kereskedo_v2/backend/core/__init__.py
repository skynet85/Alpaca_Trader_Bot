"""
core — a kereskedési rendszer TISZTA döntési logikája.

Ezek a modulok a Streamlit-alapú v1 appból származnak, ahol 508 teszt fedte
őket. Szándékosan mentesek minden UI-tól, hálózattól és brókerkapcsolattól:
csak adat megy be és döntés jön ki. Az Alpaca API-t a modulok LUSTÁN, függvényen
belül importálják (bróker-kulccsal, paraméterként), így maga a csomag alpaca
nélkül is importálható — ami a szerver tesztelhetőségének alapja.

    strategy       — indikátorok, pontozás, méretezés, stop/cél, tick-kerekítés
    pipeline       — a kanonikus döntési lánc (Jel -> Dontes)
    jeloltek       — likviditási jelöltszűrő (mit érdemes egyáltalán elemezni)
    orders         — stop-védelem, megbízás-keresés (tesztelhető formában)
    execution      — spread-mérés, quote-hihetőség, limit ár
    crypto         — kriptó-specifikus szabályok (24/7, long-only, tört qty)
    position_state — nyitott pozíciók perzisztens állapota
    assets         — kereskedhető eszközök és korrelációs csoportok
    data_sources   — makró-rezsim, earnings dátumok (külső adat)

A bróker-oldali hívásokat (élő megbízás, számla, gyertyaadat) az
app/broker.py réteg végzi — az az EGYETLEN hely, ahol az alpaca csomag él.
"""
