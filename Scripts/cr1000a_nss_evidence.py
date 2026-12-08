#!/usr/bin/env python3
"""Read NSS debugfs snapshots and an iperf3 -J result; never touches a router."""
import argparse
from ipaddress import ip_address
import json
import math
from pathlib import Path
import re

ROW = re.compile(r'^proto 6 v[46]( bridged)? if \d+/\d+ prio \d+ installed 1 age \d+ms '
                 r'fw flow rx (\d+) tx \d+ return rx (\d+) tx \d+ (\S+) -> (\S+)$')


def endpoint(value):
    host, port = value.rsplit(':', 1)
    return ip_address(host.strip('[]')), int(port)


def snapshot(text, bridged):
    result = {}
    for line in text.splitlines():
        match = ROW.fullmatch(line)
        if not match or bool(match[1]) != bridged:
            continue
        pair = endpoint(match[4]), endpoint(match[5])
        if pair in result or pair[::-1] in result:
            raise ValueError(f'ambiguous NSS tuple: {pair}')
        result[pair] = int(match[2]), int(match[3])
    return result


def counters(table, pair):
    if pair in table:
        return table[pair]
    if pair[::-1] in table:
        return table[pair[::-1]][::-1]
    return None


def evaluate(report, before, after, mode):
    if mode not in ('routed', 'bridged'):
        raise ValueError('invalid forwarding path')
    if report.get('error'):
        raise ValueError(f"iperf3 error: {report['error']}")
    test = report['start']['test_start']
    if test['protocol'] != 'TCP' or test.get('bidirectional'):
        raise ValueError('use one TCP direction at a time (ordinary or -R)')
    streams = report['start']['connected']
    if not streams or len(streams) != test['num_streams']:
        raise ValueError('iperf3 stream list is incomplete')
    bps = report['end']['sum_received']['bits_per_second']
    if not math.isfinite(bps) or bps <= 0:
        raise ValueError('missing usable receiver throughput')
    old, new = snapshot(before, mode == 'bridged'), snapshot(after, mode == 'bridged')
    direction = int(bool(test['reverse']))
    deltas = []
    seen = set()
    for stream in streams:
        pair = ((ip_address(stream['local_host']), stream['local_port']),
                (ip_address(stream['remote_host']), stream['remote_port']))
        if pair in seen:
            raise ValueError(f'duplicate iperf3 tuple: {pair}')
        seen.add(pair)
        start, end = counters(old, pair), counters(new, pair)
        if end is None:
            raise ValueError(f'no installed {mode} NSS entry for {pair}; snapshot during the run')
        delta = end[direction] - (start[direction] if start is not None else 0)
        if delta <= 0:
            raise ValueError(f'no increasing firmware RX count in the tested direction for {pair}')
        deltas.append(delta)
    return bps, deltas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['routed', 'bridged'])
    parser.add_argument('iperf', type=Path, help='client-side iperf3 -J output')
    parser.add_argument('idle', type=Path, help='NSS flows before starting iperf3')
    parser.add_argument('load', type=Path, help='NSS flows during steady iperf3 traffic')
    args = parser.parse_args()
    try:
        bps, counters_delta = evaluate(json.loads(args.iperf.read_text()), args.idle.read_text(),
                                       args.load.read_text(), args.mode)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f'NSS evidence not established: {exc}\n')
    print(f'{args.mode}: {bps / 1e9:.3f} Gbit/s; matched NSS firmware RX increments: {counters_delta}')
    print('Matched flow counters are not a full-speed verdict; compare CPU, link rate and the NSS-off run.')


if __name__ == '__main__':
    main()
