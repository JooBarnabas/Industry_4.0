# SysML/UML architektúraterv

## 1. Cél és rendszerhatár

A terv egy három munkaállomásból és két véges kapacitású köztes pufferből álló gyártósor digitális modelljét írja le. A vizsgált folyamat a szimulált munkadarab-érkezéstől a harmadik munkaállomás utáni kilépésig tart. A CPS-adatút ezt a folyamatot eseményként figyeli, majd MQTT-n eljuttatja egy feliratkozóhoz és az elemző eszközökhöz.

A modell egy lokális Windows-gépen fut. A Mosquitto broker címe 127.0.0.1:1883, az eseménytéma ipar4/gyartosor/events. A megoldásnak nincs fizikai géphez csatlakozó aktuátora: a döntési pont az elemzést végző mérnök, aki a következő futás előtt módosíthatja a config.json beállításait.

## 2. UML komponensnézet

A komponensnézet a modell, a virtuális mérőfunkció, az MQTT-adatút és az eredményfeldolgozás felelősségeit mutatja. A virtuális mérőfunkció a meglévő modellkód eseménykibocsátása; nem külön hardver vagy önálló szoftverfolyamat.

A szerkeszthető diagramforrás: [component_architecture.puml](component_architecture.puml).

## 3. UML telepítési nézet

A telepítési nézet a jelenlegi, egygépes összeállítást mutatja. A kommunikáció helyi IP-hurkon történik, ezért a broker külső hálózatról nem elérhető. A szimulátor és a feliratkozó külön Python-folyamat; a broker külön Mosquitto-folyamat vagy Windows-szolgáltatás.

A szerkeszthető diagramforrás: [deployment_diagram.puml](deployment_diagram.puml).

## 4. CPS-komponensek besorolása

| CPS-szerep | A rendszerben betöltött szerep | Megvalósítás |
|---|---|---|
| Fizikai folyamat | A három munkaállomás és a köztük haladó munkadarabok viselkedése | Szimulált gyártósor a SimPy-modellben; nincs tényleges gép |
| Logikai komponens | Folyamatmodell, kísérletvezérlés, elemzés és megjelenítés | model.py, run_experiments.py, analyze_events.py, plot_results.py |
| Jelátalakító / virtuális érzékelő | Modellállapotból gép- és pufferesemény készítése | A modell eseménykibocsátása; állapotnevek és puffer-delta mezők |
| Kommunikációs komponens | Strukturált események szállítása és fogadása | Paho MQTT-kliensek, Mosquitto, QoS 1 |
| Emberi komponens | Forgatókönyvek beállítása és mérnöki értelmezése | A mérnök módosítja a konfigurációt, majd értékeli a CSV-ket és diagramokat |
| Aktuátor | Automatikus fizikai beavatkozás | Nincs; a rendszer zárt hurkú szabályozást nem valósít meg |

## 5. Mért jelek és adatjelentés

A virtuális érzékelők nem analóg jelet vesznek fel. A szimulátorban bekövetkező állapotváltozásokat strukturált eseménnyé alakítják.

- A machine_state_changed a gép STARVED, WORKING vagy BLOCKED állapotát és az esemény szimulációs idejét közli.
- A buffer_occupancy_changed a puffer azonosítóját, a darabszám-változást (delta = +1 vagy -1), a kapacitást, valamint az érintett gépet és munkadarabot közli. Az elemző a deltaeseményekből rekonstruálja a készletet.
- A part_arrived, processing_started, processing_completed, part_transferred és part_exited események az anyagáramlás és az átfutási idő követését teszik lehetővé.
- A run_started a mérési feltételeket, a run_finished a futás lezárását jelöli.

Az események JSON-objektumok, egyedi run_id és event_id mezőkkel. Az időbélyeg a szimuláció perce, nem falióra szerinti mérési idő. A pufferadat egy esemény pillanatában mért darabszám-változást jelent, nem folyamatos mintavételezést.

## 6. Facet és mérnöki kérdés

A vizsgálat központi facetje a teljesítmény és az anyagáramlási torlódás kapcsolata. Az értékelési kérdés az, hogy a két puffer kapacitásának növelése csökkenti-e az előző gépek blokkolását, és javítja-e a sor áteresztését vagy átfutási idejét. A meglévő konfigurációban M2 megmunkálási ideje a leghosszabb; ezért a puffer növelése önmagában nem feltétlenül növeli a teljes sor kapacitását, miközben növelheti a rendszerben várakozó készletet.

A CSV-k alapján stabil érkezési ütemnél a köztes puffer nem telítődik. Túlterhelésnél a B1 puffer telített, M1 blokkolt állapotba kerül, miközben M2 végzi a szűk keresztmetszetet jelentő megmunkálást. Ez alátámasztja, hogy a pufferhatást az áteresztés, a WIP és a gépállapot-idők együtt értelmezésével kell vizsgálni.

## 7. Mérési bizonytalanság és modellkorlátok

A virtuális jel a modell belső állapotát közvetlenül közli, ezért nincs fizikai szenzor zajából, kalibrálásából vagy ADC-felbontásából eredő bizonytalanság. A fő bizonytalanság a modell érvényességi tartományából ered: a gépidők és érkezési idők állandók, a meghibásodás, selejt, átállás, szenzorzaj, hálózati késleltetés és üzenetvesztés nincs a folyamatmodellbe beépítve. Az MQTT-adatút QoS 1-et használ, amely ismételt kézbesítést is eredményezhet; az elemző az eseményazonosító alapján szűri az ismétlődést.

A futás véges, a mérési ablak a 60–300. szimulációs perc. A mérésiablak elején vagy végén rendszerben maradó munkadarabok eltérést okozhatnak a Little-törvény empirikus összevetésében. Statisztikai validálás a megállapodás szerint nem része ennek a változatnak; az eredmények a beállított determinisztikus forgatókönyvekre érvényesek.

## 8. Megvalósítási és verifikációs nyomvonal

1. A config.json meghatározza a gépidőket, az érkezési forgatókönyveket, a pufferkapacitásokat, a mérési ablakot és az MQTT-kapcsolatot.
2. A run_experiments.py minden forgatókönyv-kapacitás kombinációhoz önálló SimPy-futást indít.
3. A model.py eseményeket állít elő a munkadarab-érkezésről, feldolgozásról, gépállapotokról és puffer-változásokról.
4. A mqtt_transport.py Paho-klienssel QoS 1 üzeneteket publikál a Mosquitto brokernek.
5. A subscriber.py feliratkozik a témára, gyorsan sorba veszi a fogadott üzeneteket, majd háttérszálon JSONL-naplóba írja őket.
6. Az analyze_events.py ellenőrzi a futások lezárását, feldolgozza az eseményeket és CSV-mutatókat számol.
7. A plot_results.py összehasonlító PNG-ábrákat készít.

A verify_model.py a véges puffer miatti blokkolást, a blokkolás feloldását, a megengedett gépállapot-váltásokat, a beállított megmunkálási időket, a pufferkapacitást és az alapvető anyagáramlási eseményeket ellenőrzi. Az MQTT-adatút gyakorlati ellenőrzése során a feliratkozó minden lezárt futásról FUTÁS KÉSZ üzenetet jelez; az elemző csak teljes futásokat fogad el.

## 9. Tervezési feltételezések

A terv egy gépen futó, helyi demonstrátort ír le. A gépállapot eseményvezérelt, a pufferkészlet deltaeseményekből rekonstruálható, és valamennyi idő percben értendő. A kísérleti forgatókönyvekben a pufferek kapacitása azonos; az input sor végtelen kapacitású. A megoldás bemutatási és oktatási célú; valós gyártósor vezérlésére közvetlenül nem használható.
