"""Checks software filters and alarm logic."""
import unittest

from tclogger.processing import AlarmConfig, AlarmState, ChannelFilter


class TestFilter(unittest.TestCase):
    def test_off_passes_through(self):
        f = ChannelFilter()
        self.assertFalse(f.active)
        self.assertEqual(f.process(21.5), 21.5)

    def test_median_rejects_spike(self):
        f = ChannelFilter(median_n=3)
        out = [f.process(v) for v in (20.0, 20.1, 95.0, 20.2, 20.1)]
        self.assertLess(max(out[2:]), 20.3)  # spike never reaches the output

    def test_moving_average(self):
        f = ChannelFilter(average_n=4)
        out = [f.process(v) for v in (10, 20, 30, 40, 50)]
        self.assertEqual(out[-1], 35)

    def test_invalid_resets(self):
        f = ChannelFilter(average_n=4)
        for v in (10, 10, 10):
            f.process(v)
        self.assertIsNone(f.process(None))
        self.assertEqual(f.process(50), 50)  # old values gone

    def test_describe(self):
        self.assertEqual(ChannelFilter(5, 8).describe(), "Med5+MA8")


class TestAlarm(unittest.TestCase):
    def run_seq(self, cfg, seq, deadband=1.0):
        st, log = AlarmState(), []
        for v, s in seq:
            log += [(e.event, e.kind) for e in st.evaluate(v, s, cfg, deadband)]
        return st, log

    def test_high_with_deadband(self):
        cfg = AlarmConfig(high_on=True, high=100)
        st, log = self.run_seq(cfg, [(99, ""), (100, ""), (99.5, ""), (101, ""), (98.9, "")])
        self.assertEqual(log, [("ALARM", "HIGH"), ("CLEAR", "HIGH")])  # no chatter at 99.5/101

    def test_low(self):
        cfg = AlarmConfig(low_on=True, low=-40)
        _, log = self.run_seq(cfg, [(-30, ""), (-41, ""), (-39.5, ""), (-38, "")])
        self.assertEqual(log, [("ALARM", "LOW"), ("CLEAR", "LOW")])

    def test_open(self):
        cfg = AlarmConfig(open_on=True)
        _, log = self.run_seq(cfg, [(22, ""), (None, "OPEN"), (None, "OPEN"), (22, "")])
        self.assertEqual(log, [("ALARM", "OPEN"), ("CLEAR", "OPEN")])

    def test_open_disabled(self):
        _, log = self.run_seq(AlarmConfig(open_on=False), [(None, "OPEN")])
        self.assertEqual(log, [])

    def test_disabling_clears(self):
        cfg = AlarmConfig(high_on=True, high=50)
        st, log = self.run_seq(cfg, [(60, "")])
        cfg.high_on = False
        log += [(e.event, e.kind) for e in st.evaluate(60, "", cfg, 1.0)]
        self.assertEqual(log, [("ALARM", "HIGH"), ("CLEAR", "HIGH")])


if __name__ == "__main__":
    unittest.main()
