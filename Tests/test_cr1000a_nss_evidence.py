#!/usr/bin/env python3
"""Tests for checking NSS counters against the actual iperf3 test tuple."""
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location('evidence', Path(__file__).resolve().parents[1] / 'Scripts/cr1000a_nss_evidence.py')
assert SPEC and SPEC.loader
EVIDENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EVIDENCE)


def flow(client_port=54870, rx=0, rev=0, *, installed=1, bridged=False):
    mode = ' bridged' if bridged else ''
    return (f'proto 6 v4{mode} if 28/6 prio 0 installed {installed} age 2ms '
            f'fw flow rx {rx} tx {rx} return rx {rev} tx {rev}'
            + (f' 192.168.10.32:{client_port} -> 192.0.2.2:5201' if installed else ''))


def report(reverse=False):
    return {'start': {'test_start': {'protocol': 'TCP', 'reverse': int(reverse), 'num_streams': 1},
                      'connected': [{'local_host': '192.168.10.32', 'local_port': 54870,
                                     'remote_host': '192.0.2.2', 'remote_port': 5201}]},
            'end': {'sum_received': {'bits_per_second': 1400000000}}}


class EvidenceTests(unittest.TestCase):
    def test_identifies_forward_flow_despite_other_traffic(self):
        self.assertEqual(EVIDENCE.evaluate(report(), flow(rx=1), flow(rx=151) + '\n' + flow(client_port=54871, rx=999), 'routed'), (1400000000, [150]))

    def test_reverse_uses_return_rx(self):
        self.assertEqual(EVIDENCE.evaluate(report(True), flow(rx=50, rev=3), flow(rx=50, rev=53), 'routed'), (1400000000, [50]))

    def test_ignores_other_flows_and_requires_progress(self):
        for after in (flow(client_port=54871, rx=999), flow(rx=1), flow(installed=0)):
            with self.subTest(after=after), self.assertRaises(ValueError):
                EVIDENCE.evaluate(report(), flow(rx=1), after, 'routed')

    def test_rejects_wrong_forwarding_path(self):
        with self.assertRaises(ValueError):
            EVIDENCE.evaluate(report(), '', flow(rx=100, bridged=True), 'routed')
        self.assertEqual(EVIDENCE.evaluate(report(), '', flow(rx=100, bridged=True), 'bridged'), (1400000000, [100]))

    def test_rejects_contaminated_pre_existing_test_tuple(self):
        with self.assertRaises(ValueError):
            EVIDENCE.evaluate(report(), flow(rx=150), flow(rx=0), 'routed')

    def test_rejects_incomplete_parallel_run(self):
        partial = report()
        partial['start']['test_start']['num_streams'] = 4
        with self.assertRaises(ValueError):
            EVIDENCE.evaluate(partial, '', flow(rx=500), 'routed')


if __name__ == '__main__':
    unittest.main()
