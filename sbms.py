"""Smartes Batteriemanagement: Datenhaltung und Abläufe ohne Hardwaretreiber.

Alle Spannungen sind Volt pro Zelle, Ströme Ampere und Temperaturen Grad Celsius.
Die Grenzwerte müssen zum konkreten Akku und Ladegerät passen.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import sqlite3
from typing import Optional


def now() -> datetime:
    return datetime.now(timezone.utc)


def json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    return value


def finite(value: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class Battery:
    akku_id: str
    manufacturer: str
    model: str
    chemistry: str
    cells: int
    capacity_mah: float
    balancer: bool
    min_cell_v: float
    max_cell_v: float
    storage_min_v: float
    storage_max_v: float
    max_charge_a: float
    min_temp_c: float
    max_temp_c: float
    max_cell_delta_v: float

    def validate(self) -> None:
        if not all(isinstance(s, str) and s.strip() for s in (self.akku_id, self.manufacturer, self.model, self.chemistry)):
            raise ValueError('Akku-ID, Hersteller, Modell und Zellchemie sind erforderlich')
        if not isinstance(self.cells, int) or isinstance(self.cells, bool) or self.cells < 1:
            raise ValueError('Die Zellenzahl muss eine positive ganze Zahl sein')
        if not isinstance(self.balancer, bool):
            raise ValueError('Balancer muss wahr oder falsch sein')
        values = (self.capacity_mah, self.min_cell_v, self.max_cell_v, self.storage_min_v,
                  self.storage_max_v, self.max_charge_a, self.min_temp_c, self.max_temp_c,
                  self.max_cell_delta_v)
        if not all(finite(v) for v in values):
            raise ValueError('Grenzwerte müssen endliche Zahlen sein')
        if not (0 < self.min_cell_v <= self.storage_min_v <= self.storage_max_v <= self.max_cell_v
                and self.capacity_mah > 0 and self.max_charge_a > 0
                and self.min_temp_c < self.max_temp_c and self.max_cell_delta_v >= 0):
            raise ValueError('Ungültige Akku-Grenzwerte')


@dataclass(frozen=True)
class Measurement:
    cell_voltages: list[float]
    temperature_c: Optional[float]
    balancer_connected: bool
    measured_at: str

    @classmethod
    def create(cls, cell_voltages: list[float], temperature_c: Optional[float], balancer_connected: bool) -> Measurement:
        return cls(cell_voltages, temperature_c, balancer_connected, now().isoformat())


@dataclass(frozen=True)
class CheckResult:
    akku_id: str
    usage: str
    status: str
    recommendation: str
    warnings: list[str]
    measurement: Measurement
    checked_at: str


class SimulatedCharger:
    """Testadapter: zeichnet Befehle auf; steuert keine echte Hardware."""
    def __init__(self, max_current_a: float = 5.0):
        if not finite(max_current_a) or max_current_a <= 0:
            raise ValueError('Ungültiger maximaler Gerätestrom')
        self.max_current_a = max_current_a
        self.active: dict[str, dict] = {}

    def start(self, akku_id: str, mode: str, current_a: float) -> None:
        if akku_id in self.active:
            raise ValueError('Für diesen Akku läuft bereits eine Ladung')
        self.active[akku_id] = {'mode': mode, 'current_a': current_a}

    def stop(self, akku_id: str) -> None:
        if akku_id not in self.active:
            raise ValueError('Keine aktive Ladung für diesen Akku')
        del self.active[akku_id]


class SBMS:
    USAGES = {'Lagerung', 'Betrieb', 'Charging_automatic', 'Charging_manuell', 'Charging_foreign'}
    CHECK_VALIDITY = timedelta(minutes=5)

    def __init__(self, database: str = 'sbms.sqlite3', charger: Optional[SimulatedCharger] = None):
        self.db = sqlite3.connect(database)
        self.db.row_factory = sqlite3.Row
        self.charger = charger if charger is not None else SimulatedCharger()
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS batteries (id TEXT PRIMARY KEY, profile TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, battery_id TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
        ''')
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def _event(self, akku_id: str, kind: str, data: dict) -> None:
        self.db.execute('INSERT INTO events (battery_id,time,kind,data) VALUES (?,?,?,?)',
                        (akku_id, now().isoformat(), kind, json.dumps(json_safe(data), ensure_ascii=False, allow_nan=False)))
        self.db.commit()

    def _battery(self, akku_id: str) -> Battery:
        row = self.db.execute('SELECT profile FROM batteries WHERE id=? AND active=1', (akku_id,)).fetchone()
        if row is None:
            raise ValueError('Akku unbekannt oder entfernt')
        return Battery(**json.loads(row['profile']))

    def history(self, akku_id: str) -> list[dict]:
        rows = self.db.execute('SELECT time,kind,data FROM events WHERE battery_id=? ORDER BY id', (akku_id,)).fetchall()
        return [{'time': r['time'], 'kind': r['kind'], 'data': json.loads(r['data'])} for r in rows]

    def add(self, battery: Battery, next_usage: str) -> None:
        battery.validate()
        if next_usage not in self.USAGES:
            raise ValueError('Ungültiger nächster Nutzungszustand')
        try:
            self.db.execute('INSERT INTO batteries (id,profile) VALUES (?,?)',
                            (battery.akku_id, json.dumps(asdict(battery), ensure_ascii=False, allow_nan=False)))
            self.db.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError('Akku-ID ist bereits registriert') from exc
        self._event(battery.akku_id, 'registration', {'next_usage': next_usage})

    def check(self, akku_id: str, next_usage: str, measurement: Measurement) -> CheckResult:
        battery = self._battery(akku_id)
        if next_usage not in self.USAGES:
            raise ValueError('Ungültiger nächster Nutzungszustand')
        warnings = self._measurement_problems(battery, measurement)
        if warnings:
            status, recommendation = 'GESPERRT', 'Keine Ladung empfehlen; Ursache klären.'
        elif next_usage == 'Lagerung':
            low, high = min(measurement.cell_voltages), max(measurement.cell_voltages)
            if low < battery.storage_min_v and high > battery.storage_max_v:
                recommendation = 'Zellen liegen auf beiden Seiten des Lagerbereichs; prüfen.'
            elif low < battery.storage_min_v:
                recommendation = 'Storage-Laden prüfen.'
            elif high > battery.storage_max_v:
                recommendation = 'Storage-Entladen prüfen.'
            else:
                recommendation = 'Zellspannungen liegen im Lagerbereich.'
            status = 'LAGEREMPFEHLUNG'
        else:
            status, recommendation = {
                'Betrieb': ('BETRIEBSEMPFEHLUNG', 'Ladezustand und Eignung für den Einsatz prüfen.'),
                'Charging_automatic': ('ADAPTIVE LADEEMPFEHLUNG', 'Ladeeinstellungen aus dem Profil ableiten.'),
                'Charging_manuell': ('MANUELLE LADEEMPFEHLUNG', 'Ladeeinstellungen manuell wählen und prüfen.'),
                'Charging_foreign': ('FREMDLADUNG DOKUMENTIEREN', 'Messwerte sichern und nach Fremdladung erneut prüfen.'),
            }[next_usage]
        result = CheckResult(akku_id, next_usage, status, recommendation, warnings, measurement, now().isoformat())
        self._event(akku_id, 'check', asdict(result))
        return result

    def _measurement_problems(self, b: Battery, m: Measurement) -> list[str]:
        problems = []
        try:
            measured_at = datetime.fromisoformat(m.measured_at)
            age = now() - measured_at
            if age < timedelta(0) or age > self.CHECK_VALIDITY:
                problems.append('Messung ist nicht aktuell')
        except (ValueError, TypeError):
            problems.append('Ungültiger Messzeitpunkt')
        if not isinstance(m.balancer_connected, bool):
            problems.append('Balancerstatus ungültig')
        elif b.balancer and not m.balancer_connected:
            problems.append('Balanceranschluss fehlt')
        if not isinstance(m.cell_voltages, list) or len(m.cell_voltages) != b.cells or not all(finite(v) for v in m.cell_voltages):
            problems.append('Zellspannungen fehlen oder Zellenzahl stimmt nicht')
        else:
            if any(not b.min_cell_v <= v <= b.max_cell_v for v in m.cell_voltages):
                problems.append('Zellspannung außerhalb der Akku-Grenzen')
            if max(m.cell_voltages) - min(m.cell_voltages) > b.max_cell_delta_v:
                problems.append('Zellspannungsabweichung zu groß')
        if not finite(m.temperature_c) or not b.min_temp_c <= m.temperature_c <= b.max_temp_c:
            problems.append('Temperatur fehlt oder liegt außerhalb der Akku-Grenzen')
        return problems

    def _authorized_check(self, akku_id: str, usage: str) -> Battery:
        battery = self._battery(akku_id)
        if akku_id in self.charger.active:
            raise ValueError('Für diesen Akku läuft bereits eine Ladung')
        rows = self.history(akku_id)
        if not rows or rows[-1]['kind'] != 'check':
            raise ValueError('Ein neuer Check ist erforderlich')
        data = rows[-1]['data']
        try:
            age = now() - datetime.fromisoformat(data['checked_at'])
        except (ValueError, TypeError):
            raise ValueError('Ungültiger Checkzeitpunkt') from None
        if age < timedelta(0) or age > self.CHECK_VALIDITY or data['usage'] != usage or data['status'] == 'GESPERRT':
            raise ValueError('Check abgelaufen, gesperrt oder für einen anderen Zweck')
        if self._measurement_problems(battery, Measurement(**data['measurement'])):
            raise ValueError('Messung ist nicht mehr gültig')
        return battery

    def _start(self, akku_id: str, usage: str, mode: str, current_a: float) -> None:
        b = self._authorized_check(akku_id, usage)
        if mode not in {'normal', 'fast', 'balance'}:
            raise ValueError('Unbekanntes Ladeprogramm')
        if mode == 'balance' and not b.balancer:
            raise ValueError('Balance-Laden erfordert einen Balanceranschluss')
        if not finite(current_a) or not 0 < current_a <= min(b.max_charge_a, self.charger.max_current_a):
            raise ValueError('Ladestrom außerhalb der Akku- oder Geräte-Grenzen')
        self.charger.start(akku_id, mode, current_a)
        self._event(akku_id, 'charging_started', {'mode': mode, 'current_a': current_a, 'usage': usage})

    def adaptive_charging(self, akku_id: str, confirmed: bool = False) -> None:
        if confirmed is not True:
            raise ValueError('Ladeeinstellungen müssen bestätigt werden')
        b = self._battery(akku_id)
        # Konservativer Vorschlag: höchstens 0,5 C und nie über Akku- oder Gerätegrenze.
        current = min(b.capacity_mah / 1000 * 0.5, b.max_charge_a, self.charger.max_current_a)
        self._start(akku_id, 'Charging_automatic', 'balance' if b.balancer else 'normal', current)

    def manuell_charging(self, akku_id: str, mode: str, current_a: float, confirmed: bool = False) -> None:
        if confirmed is not True:
            raise ValueError('Ladeeinstellungen müssen bestätigt werden')
        self._start(akku_id, 'Charging_manuell', mode, current_a)

    def monitor_charging(self, akku_id: str, measurement: Measurement, stop_requested: bool = False) -> list[str]:
        b = self._battery(akku_id)
        if akku_id not in self.charger.active:
            raise ValueError('Keine aktive Ladung für diesen Akku')
        problems = self._measurement_problems(b, measurement)
        if problems or stop_requested:
            self.stop_charging(akku_id, '; '.join(problems) if problems else 'Stopp angefordert', measurement)
        else:
            self._event(akku_id, 'charging_measurement', asdict(measurement))
        return problems

    def stop_charging(self, akku_id: str, reason: str = 'Manuell beendet', measurement: Optional[Measurement] = None) -> None:
        self.charger.stop(akku_id)
        self._event(akku_id, 'charging_stopped', {'reason': reason, 'measurement': asdict(measurement) if measurement else None})

    def remove(self, akku_id: str, confirmed: bool = False) -> None:
        self._battery(akku_id)
        if confirmed is not True:
            raise ValueError('Entfernung muss bestätigt werden')
        if akku_id in self.charger.active:
            raise ValueError('Ladevorgang zuerst stoppen')
        self.db.execute('UPDATE batteries SET active=0 WHERE id=?', (akku_id,))
        self.db.commit()
        self._event(akku_id, 'removed', {})

    def foreign_charging(self, akku_id: str, details: str = '') -> None:
        self._authorized_check(akku_id, 'Charging_foreign')
        self._event(akku_id, 'foreign_charging_pending', {'details': details, 'follow_up_required': True})

    def foreign_charging_follow_up(self, akku_id: str, measurement: Measurement) -> CheckResult:
        events = self.history(akku_id)
        if not events or events[-1]['kind'] != 'foreign_charging_pending':
            raise ValueError('Keine offene Fremdladung vorhanden')
        result = self.check(akku_id, 'Betrieb', measurement)
        self._event(akku_id, 'foreign_charging_follow_up', {'status': result.status, 'warnings': result.warnings})
        return result

    def undocumented_charging(self, akku_id: str, measurement: Measurement, details: str = '') -> dict:
        self._battery(akku_id)
        events = self.history(akku_id)
        previous = next((e['data']['measurement'] for e in reversed(events) if e['kind'] == 'check'), None)
        if previous is None:
            raise ValueError('Keine Vergleichsmessung vorhanden')
        result = self.check(akku_id, 'Betrieb', measurement)
        old = previous['cell_voltages']
        new = measurement.cell_voltages
        comparable = (len(old) == len(new) and bool(old) and all(finite(v) for v in old + new))
        changes = [round(b-a, 4) for a, b in zip(old, new)] if comparable else None
        report = {'voltage_changes_v': changes, 'details': details or 'unbekannt',
                  'interpretation': 'Spannungsänderungen belegen für sich allein keine Ladung.',
                  'warnings': result.warnings}
        self._event(akku_id, 'undocumented_change', report)
        return report
