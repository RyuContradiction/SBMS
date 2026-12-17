# Smart Battery Management System

`sbms.py` bildet die Abläufe aus dem PAP als Python-Modul ab. Es benötigt Python 3.9 oder neuer und verwendet SQLite aus der Standardbibliothek.

**Der enthaltene Ladegerät-Adapter ist ausschließlich eine Simulation.** Es gibt noch keine Anbindung an iMAX, RFID, Sensoren oder ein Display. Die Überwachung muss regelmäßig von der späteren Anwendung aufgerufen werden; es läuft kein Hintergrundprozess. Ein Neustart verliert den simulierten Ladezustand. Für echte Akkus sind Geräteprotokoll, unabhängige Schutzmechanismen, zuverlässige Überwachung und geprüfte akkugenaue Grenzwerte erforderlich. Spannungswerte allein bestimmen keinen zuverlässigen Ladezustand (SoC).

Beispiel mit fiktiven Werten, nur zum Testen:

```python
from sbms import SBMS, Battery, Measurement

system = SBMS('sbms.sqlite3')
akku = Battery(
    akku_id='RFID-001', manufacturer='Beispiel', model='Test', chemistry='LiPo',
    cells=2, capacity_mah=1000, balancer=True,
    min_cell_v=3.0, max_cell_v=4.2, storage_min_v=3.75, storage_max_v=3.85,
    max_charge_a=1.0, min_temp_c=0, max_temp_c=40, max_cell_delta_v=0.1,
)
system.add(akku, 'Charging_automatic')
messung = Measurement.create([3.8, 3.81], 22.0, True)
print(system.check(akku.akku_id, 'Charging_automatic', messung))
system.adaptive_charging(akku.akku_id, confirmed=True)  # Simulation
system.monitor_charging(akku.akku_id, Measurement.create([3.82, 3.83], 22, True))
system.stop_charging(akku.akku_id, 'Test beendet')
print(system.history(akku.akku_id))
system.close()
```

Für manuelles Laden `check(..., 'Charging_manuell', ...)` und anschließend `manuell_charging(..., mode='balance', current_a=..., confirmed=True)` verwenden. Fremdladung wird nach einem Check mit `foreign_charging` vorgemerkt und mit `foreign_charging_follow_up` abgeschlossen. `undocumented_charging` vergleicht eine neue Messung mit dem letzten Check und dokumentiert die Abweichung; sie beweist keine Ladung. `remove(..., confirmed=True)` markiert einen Akku als entfernt und erhält seine Historie.

Die Prüfung gilt fünf Minuten und wird durch nachfolgende Ereignisse ungültig. Auch Akkus ohne Balancer benötigen in diesem Prototyp vollständige Einzelzellmessungen und eine Temperaturmessung; andernfalls wird die Ladung gesperrt. Lagerung erzeugt eine Empfehlung und startet keinen Lade- oder Entladevorgang. SoC und SoH werden nicht geschätzt. Die Profile müssen vor der Registrierung vollständig und passend zum konkreten Akku vorliegen.

Tests ausführen: `python3 -m unittest -v`
