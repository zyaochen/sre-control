"""Tests for arith.py against the worked examples in the book: python3 -m unittest discover -s tools"""

import contextlib
import io
import unittest

import arith


class ArithTest(unittest.TestCase):
    def test_queueing(self):
        self.assertAlmostEqual(arith.little(200, 0.05), 10)
        mean, p99 = arith.mm1(0.9, 10)
        self.assertAlmostEqual(mean, 100)
        self.assertAlmostEqual(p99, 460.517, places=3)
        with self.assertRaises(ValueError):
            arith.mm1(1.0, 10)
        # Erlang C for c=1 reduces to rho
        self.assertAlmostEqual(arith.erlang_c(1, 0.7), 0.7)
        slow, leaf = arith.fanout(0.01, 100)
        self.assertAlmostEqual(slow, 0.634, places=3)
        self.assertAlmostEqual(leaf, 0.9999, places=4)

    def test_loop_stability_and_hpa(self):
        # d=0 gives K < 2; d=2 gives 2 sin(pi/10) = 0.618
        self.assertAlmostEqual(arith.k_max(0), 2.0)
        self.assertAlmostEqual(arith.k_max(2), 0.618, places=3)
        self.assertAlmostEqual(arith.ewma_samples(1 / 8, 0.9), 17.24, places=2)
        self.assertEqual(arith.hpa_desired(10, 90, 60), 15)
        self.assertEqual(arith.hpa_desired(10, 65, 60), 10)  # inside the 10% tolerance

    def test_retries_and_throttling(self):
        mult, _ = arith.layered_attempts(1.0, 3, 3)
        self.assertAlmostEqual(mult, 64)  # every attempt fails: 4^3
        mult, _ = arith.layered_attempts(1.0, 3, 3, budget=0.1)
        self.assertAlmostEqual(mult, 1.1**3)
        self.assertAlmostEqual(arith.token_breakeven(0.1), 0.0909, places=4)
        self.assertAlmostEqual(arith.throttle_drop(1000, 300), 400 / 1001)
        self.assertEqual(arith.throttle_drop(100, 60), 0.0)
        rows = arith.codel_schedule(2)
        self.assertAlmostEqual(rows[1][2], 100 + 100 / 2**0.5)

    def test_breakers_and_ejection(self):
        k, one, anyp = arith.false_trip(10, 0.5, 0.2, 100)
        self.assertEqual(k, 5)
        self.assertAlmostEqual(one, 0.0328, places=4)
        self.assertAlmostEqual(anyp, 0.964, places=3)
        load, sat, safe = arith.ejection(0.6, 0.25)
        self.assertAlmostEqual(load, 0.8)
        self.assertAlmostEqual(sat, 0.4)
        self.assertAlmostEqual(safe, 0.294, places=3)
        self.assertEqual(arith.ejection_times(30, 300, 12)[-3:], [300, 300, 300])
        self.assertEqual(arith.ejection_times(30, 300, 10)[-1], 300)

    def test_scaling_and_reconcile(self):
        h, u = arith.reactive_headroom(4000, 10, 240, 0.1)
        self.assertAlmostEqual(h, 0.7)
        self.assertAlmostEqual(u, 0.588, places=3)
        sd, b, _ = arith.forecast_buffer(4000, 100, 16)
        self.assertAlmostEqual(sd, 400)
        self.assertAlmostEqual(b, 930.54, places=2)
        self.assertEqual(arith.item_backoff(0.005, 1000, 20), (1000, 18))
        self.assertAlmostEqual(arith.bucket_tail(1000, 10, 100), 90)
        self.assertEqual(arith.lease_margin(15, 10, 2), (12, 3, 1.25))

    def test_change_control_statistics(self):
        self.assertEqual(arith.canary_catch(0.01, 0.95), 299)
        self.assertAlmostEqual(arith.sample_size(0.001, 0.002), 23510.1, places=1)
        lo, hi = arith.sprt_bounds(0.05, 0.2)
        self.assertAlmostEqual(lo, -1.5581, places=4)
        self.assertAlmostEqual(hi, 2.7726, places=4)
        self.assertAlmostEqual(arith.fwer(20, 0.05)[0], 0.6415, places=4)
        self.assertEqual(arith.flagger_times(1, 50, 10, 5), (5, 5))

    def test_power_and_health_checks(self):
        s, loss = arith.powercap(0.1, 0.5)
        self.assertAlmostEqual(s, 0.928, places=3)
        self.assertAlmostEqual(loss, 0.072, places=3)
        self.assertIsNone(arith.powercap(0.6, 0.5))
        self.assertAlmostEqual(arith.runs_needed(0.5, 1), 2)
        self.assertAlmostEqual(arith.flaps_per_hour(0.1, 3, 2, 10), 0.647, places=3)

    def test_gpu_and_training_control(self):
        # CTL-18 §3.1: 1 GPU at 1320/1980 MHz, 80% compute, 512 GPUs -> x1.400, 71.4%, 146.3 wasted
        mult, tput, wasted = arith.bsp_straggler(1320, 1980, 0.8, 512)
        self.assertAlmostEqual(mult, 1.400, places=3)
        self.assertAlmostEqual(tput, 0.7143, places=4)
        self.assertAlmostEqual(wasted, 146.286, places=2)
        # CTL-19 §2.2: delta=3 min, M=180 min, R=6 min -> Young 32.86, Daly 30.89, ETTR 80.12%
        ty, td, ettr = arith.daly_checkpoint(3.0, 180.0, 6.0)
        self.assertAlmostEqual(ty, 32.86, places=2)
        self.assertAlmostEqual(td, 30.89, places=2)
        self.assertAlmostEqual(ettr, 0.8012, places=4)
        # CTL-19 §4.2: OPT-175B N=124 hosts, S=4 buffer hosts -> 96.875%, 31.0 wasted draws
        p_hit, wasted_draws = arith.unquarantined_rehit(124, 4)
        self.assertAlmostEqual(p_hit, 124 / 128)
        self.assertAlmostEqual(wasted_draws, 31.0)

    def test_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(arith.main(["samplesize", "0.001", "0.002"]), 0)
        self.assertIn("23,511", out.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(arith.main(["nosuch", "1"]), 2)
            self.assertEqual(arith.main(["mm1", "1.2", "10"]), 2)


if __name__ == "__main__":
    unittest.main()
