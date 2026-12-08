#!/usr/bin/env python3
"""Run the actual mac80211.uc generator with synthetic board/radio inputs."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

GENERATOR = Path('package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc')


def run(openwrt, command):
    with tempfile.TemporaryDirectory(prefix='cr1000a-wifi-') as scratch:
        path = Path(scratch)
        (path / 'fs.uc').write_text('''export function readfile(path) {
          return path == '/tmp/sysinfo/board_name' ? board + '\\n' : '02:00:00:12:34:56';
        }
''')
        (path / 'uci.uc').write_text('''export function cursor() {
          return { get_all: function() { return saved; } };
        }
''')
        (path / 'wifi').mkdir()
        (path / 'wifi/utils.uc').write_text('''export function board_wlan() { return radios; }\n''')
        (path / 'provision.uc').write_text('''export function open() {
          return { init: function() {}, get: function() { return provision_country; } };
        }
''')
        source = openwrt / GENERATOR
        radios: dict[str, object] = {'defaults': {'country': 'US'}}
        for i, band in enumerate(('2G', '5G', '6G')):
            radios[f'phy{i}'] = {'info': {'bands': {band: {'max_width': 80, 'he': True}}},
                                 'bands': {band: {'default_channel': 'auto'}}, 'path': f'platform/test{i}'}

        def generate(board, saved):
            data = {'board': board, 'saved': saved, 'radios': radios, 'provision_country': 'DE'}
            text = subprocess.check_output([*command, '-L', scratch, '-D', json.dumps(data), str(source)], text=True)
            return dict(line.removeprefix('set ').split('=', 1) for line in text.splitlines() if line.startswith('set '))

        fresh = generate('verizon,cr1000a', {})
        for i in range(3):
            assert fresh[f'wireless.radio{i}.country'] == "'CN'", fresh
            assert f'wireless.radio{i}.txpower' not in fresh, fresh
        assert fresh['wireless.radio2.disabled'] == "'1'", fresh
        assert all(f'wireless.radio{i}.disabled' not in fresh for i in (0, 1)), fresh
        print('ok: CR1000A CN / automatic power / 6 GHz disabled')
        other = generate('verizon,another-board', {})
        assert all(other[f'wireless.radio{i}.country'] == "'DE'" for i in range(3)), other
        assert not any(f'wireless.radio{i}.disabled' in other for i in range(3)), other
        print('ok: other boards retain provisioned defaults')
        saved = {'radio0': {'.type': 'wifi-device', 'path': 'platform/test0', 'country': 'CN', 'txpower': 12}}
        old = generate('verizon,cr1000a', saved)
        assert not any(k == 'wireless.radio0' or k.startswith('wireless.radio0.') for k in old), old
        assert old['wireless.radio2.disabled'] == "'1'", old
        print('ok: existing user radio section is not overwritten')


if __name__ == '__main__':
    if len(sys.argv) < 3:
        raise SystemExit(f'usage: {sys.argv[0]} OPENWRT_DIR UCODE_COMMAND [ARGS...]')
    run(Path(sys.argv[1]), sys.argv[2:])
