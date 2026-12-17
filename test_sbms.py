import unittest
from datetime import timedelta
from sbms import Battery, Measurement, SBMS, now


def battery():
    return Battery('a', 'Firma', 'Modell', 'LiPo', 2, 1000, True, 3, 4.2, 3.75, 3.85, 1, 0, 40, 0.1)


def measurement(volts=None, temp=20, connected=True):
    return Measurement.create(volts if volts is not None else [3.8, 3.81], temp, connected)


class SBMSTest(unittest.TestCase):
    def setUp(self):
        self.s = SBMS(':memory:')
        self.s.add(battery(), 'Betrieb')

    def tearDown(self):
        self.s.close()

    def test_automatic_charging_and_safety_stop(self):
        self.s.check('a', 'Charging_automatic', measurement())
        self.s.adaptive_charging('a', confirmed=True)
        self.assertEqual(self.s.charger.active['a']['current_a'], 0.5)
        self.assertTrue(self.s.monitor_charging('a', measurement([3.8, 4.3])))
        self.assertNotIn('a', self.s.charger.active)
        self.assertEqual(self.s.history('a')[-1]['kind'], 'charging_stopped')

    def test_blocked_or_stale_check_cannot_start(self):
        self.s.check('a', 'Charging_automatic', measurement(connected=False))
        with self.assertRaises(ValueError):
            self.s.adaptive_charging('a', confirmed=True)
        old = Measurement([3.8, 3.8], 20, True, (now() - timedelta(minutes=10)).isoformat())
        self.assertEqual(self.s.check('a', 'Charging_automatic', old).status, 'GESPERRT')

    def test_manual_limits_and_removal(self):
        self.s.check('a', 'Charging_manuell', measurement())
        with self.assertRaises(ValueError):
            self.s.manuell_charging('a', 'balance', 2, confirmed=True)
        self.s.manuell_charging('a', 'balance', 1, confirmed=True)
        with self.assertRaises(ValueError):
            self.s.remove('a', confirmed=True)
        self.s.stop_charging('a')
        self.s.remove('a', confirmed=True)
        self.assertEqual(self.s.history('a')[-1]['kind'], 'removed')

    def test_foreign_and_undocumented_change(self):
        self.s.check('a', 'Charging_foreign', measurement())
        self.s.foreign_charging('a', 'extern')
        follow = self.s.foreign_charging_follow_up('a', measurement([3.9, 3.9]))
        self.assertEqual(follow.status, 'BETRIEBSEMPFEHLUNG')
        report = self.s.undocumented_charging('a', measurement([4.0, 4.0]))
        self.assertEqual(report['voltage_changes_v'], [0.1, 0.1])

    def test_storage_and_invalid_measurements(self):
        self.assertEqual(self.s.check('a', 'Lagerung', measurement()).status, 'LAGEREMPFEHLUNG')
        self.assertEqual(self.s.check('a', 'Charging_manuell', measurement([float('nan'), 3.8])).status, 'GESPERRT')

if __name__ == '__main__':
    unittest.main()
