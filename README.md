# Háromállomásos gyártósor diszkrét eseményű szimulációja

A projekt egy három egymás után kapcsolt munkaállomásból és két véges kapacitású pufferből álló gyártósort modellez. A Python- és SimPy-modell eseményeit virtuális érzékelőadatként MQTT-n küldi a Mosquitto brokernek; a feliratkozó program az üzeneteket JSONL-fájlba naplózza. A futások összehasonlítása a pufferkapacitás, az anyagáramlás és a gépállapotok kapcsolatát vizsgálja.

## Modellhatár és feltételezések

- A rendszerhatár az első gép előtti érkezési sortól a harmadik gép utáni kilépésig tart.
- M1, M2 és M3 egy-egy munkadarabot dolgoz fel egyszerre. A megmunkálási idők alapértelmezésben rendre 3, 5 és 4 perc.
- Egyféle munkadarab érkezik; selejt, átállás, meghibásodás és javítás nincs modellezve.
- A bemeneti sor korlátlan. A két gépközi puffer FIFO-sorrendű, kapacitásukat a kísérlet változtatja.
- Az érkezési ütem állandó egy futáson belül. A munkadarabok alapértelmezés szerint a 0. percben, majd az `arrival_interval` szerint érkeznek.
- A `STARVED` állapot azt jelenti, hogy a gép munkadarabra vár; a `WORKING` megmunkálást, a `BLOCKED` megtelt kimeneti puffer miatti várakozást jelöl.
- A konfiguráció szemléltető, nem valós üzemi mérésből származik.

## Kísérleti terv

A `config.json` kísérleti beállítása három pufferkapacitást (`1`, `2`, `4`) hasonlít össze két terhelés mellett. A stabil forgatókönyv 6 percenként, a túlterhelt 4 percenként érkeztet munkadarabot; az adott forgatókönyvön belül minden kapacitásváltozat azonos érkezési, megmunkálási, bemelegítési és futási feltételeket használ. A futáshorizont 300 perc, ebből az első 60 perc bemelegítési szakasz, amelyet az elemzés nem vesz figyelembe.

Az alapgépek közül M2 a szűk keresztmetszet: 5 perces megmunkálási ideje legfeljebb 0,2 darab/perc elméleti ütemet jelent. A stabil forgatókönyv névleges érkezési rátája ennél alacsonyabb (1/6 darab/perc), a túlterhelté magasabb (1/4 darab/perc). Ezek a beállítások a pufferhatás és a torlódás szemléltetésére szolgálnak.

## Események és mutatók

A modell gépállapot-váltásokat, érkezést, megmunkáláskezdetet és -befejezést, átadást, kilépést, valamint pufferfoglaltság-változást publikál. Az események egyedi `run_id` és `event_id` mezővel, szimulációs idővel, forgatókönyvvel és az eseményhez tartozó gép-, munkadarab- vagy pufferadatokkal rendelkeznek. A pufferesemény deltaértéke és kapacitása alapján a foglaltság visszaépíthető.

Az elemzés a mérési szakaszra futásonként számítja az áteresztést, a befejezett munkadarabok átlagos átfutási idejét, az időátlagos teljes rendszer-WIP-et, továbbá gépenként az `WORKING`, `STARVED` és `BLOCKED` állapotok idejét. Külön kimutatás készül a puffer átlagos és maximális foglaltságáról. A Little-törvény szerinti `WIP ≈ áteresztés × átlagos átfutási idő` összevetés is szerepel; véges futáson és mérésiablak-határok mellett az eltérés önmagában nem bizonyít modellhibát.

## Futtatás

Szükséges a Python 3.9 vagy újabb, a függőségek a `requirements.txt` fájlban szerepelnek. A kapacitás-összehasonlításhoz helyben futó Mosquitto broker kell. A csomagok telepítése:

```powershell
python -m pip install -r requirements.txt
```

Indítsd el a Mosquitto brokert, majd külön terminálban először a feliratkozót, utána a kísérleteket:

```powershell
python subscriber.py
```

```powershell
python run_experiments.py
```

Várd meg, amíg a feliratkozó mind a hat `FUTÁS KÉSZ` sort kiírja (az utolsóban `6 befejezett futás a 6-ból` szerepel), majd állítsd le a feliratkozót `Ctrl+C`-vel. A feliratkozó az eseményeket háttérszálon naplózza, így nem kell minden egyes eseményt külön terminálsorban kiírnia. Ezután dolgozd fel a teljes naplót és készítsd el az ábrákat:

```powershell
python analyze_events.py
python plot_results.py
```

A napló alapértelmezett helye `logs/mqtt_events.jsonl`. Az elemző a következő, szövegesen feldolgozható táblázatokat menti az `analysis` mappába: `run_metrics.csv`, `comparison_metrics.csv`, `machine_state_durations.csv`, `buffer_metrics.csv` és `buffer_occupancy.csv`. Az ábrák: `performance_vs_buffer_capacity.png`, `machine_states_vs_buffer_capacity.png` és `buffer_inventory_vs_capacity.png`.

Az ellenőrző modell-eset későbbi futtatásával a véges puffer miatti blokkolás, annak feloldása, az állapotok és az alapvető anyagáramlási események vizsgálhatók broker nélkül:

```powershell
python verify_model.py
```

Az MQTT-adatút ellenőrzéséhez a feliratkozó termináljában megjelenő `FOGADVA` sorok és a JSONL-napló használható; az elemző a hiányos futásokat nem dolgozza fel. A broker címe, témája, QoS-szintje, a modell alapbeállításai és a kísérleti forgatókönyvek a `config.json` fájlban módosíthatók.
