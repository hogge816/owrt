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
        (path / 'fs.uc').write_text('''export function readfile(p) {
          return p == '/tmp/sysinfo/board_name' ? board + '\\n' : '02:00:00:12:34:56';
        }
        export function open(p, m) {
          return { close: function() {}, lock: function() { return true; } };
        }
        export function stat(p) {
          return p == '/etc/config/wireless' ? { size: 1 } : null;
        }
        export function glob() { return []; }
        export function realpath(p) { return p; }
        export function unlink() { return true; }
''')
        (path / 'uci.uc').write_text('''export function cursor() {
          let entries = [];
          return {
            get_all: function(p) { return p == '/etc/config/wireless' ? saved : null; },
            get_first: function() { return 'CR1000A'; },
            set: function(pkg, sec, opt, val) {
              if (val != null)
                push(entries, `${pkg}.${sec}.${opt}=${val}`);
              return true;
            },
            commit: function() {
              print(join("\\n", entries) + "\\n");
              return true;
            }
          };
        }
''')
        (path / 'ubus.uc').write_text('''export function connect() { return null; }
        export function error() { return null; }
''')
        (path / 'wifi').mkdir()
        (path / 'wifi/utils.uc').write_text('''export function find_phy() { return null; }
        export function json_file_read() { return { model: { id: 'verizon,cr1000a' }, wlan: radios }; }
''')
        (path / 'wifi/channels.uc').write_text('''export function maximum_channel_plan() { return null; }
''')
        (path / 'provision.uc').write_text('''export function open() {
          return { init: function() {}, get: function() { return provision_country; } };
        }
''')
        source = openwrt / GENERATOR
        radios: dict[str, object] = {'defaults': {'country': 'US'}}
        for i, band in enumerate(('2G', '5G', '6G')):
            radios[f'phy{i}'] = {
                'info': {'bands': {band: {'max_width': 80, 'he': True}}, 'radios': []},
                'path': f'platform/test{i}',
            }

        def generate(board, saved):
            data = {'board': board, 'saved': saved, 'radios': radios, 'provision_country': 'DE'}
            text = subprocess.check_output([*command, '-L', scratch, '-D', json.dumps(data), str(source)], text=True)
            return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)

        fresh = generate('verizon,cr1000a', {})
        for i in range(3):
            assert fresh[f'wireless.radio{i}.country'] == 'CN', fresh
            assert f'wireless.radio{i}.txpower' not in fresh, fresh
        assert fresh['wireless.radio2.disabled'] == '1', fresh
        assert all(f'wireless.radio{i}.disabled' not in fresh for i in (0, 1)), fresh
        assert fresh['wireless.default_radio0.ssid'] == 'CR1000A-Verizon-2.4G', fresh
        print('ok: CR1000A CN / automatic power / 6 GHz disabled / upstream SSID')
        other = generate('verizon,another-board', {})
        assert all(other[f'wireless.radio{i}.country'] == 'DE' for i in range(3)), other
        assert not any(f'wireless.radio{i}.disabled' in other for i in range(3)), other
        print('ok: other boards retain provisioned defaults')
        saved = {'radio0': {'.type': 'wifi-device', 'path': 'platform/test0', 'country': 'CN', 'txpower': 12}}
        old = generate('verizon,cr1000a', saved)
        assert not any(k == 'wireless.radio0' or k.startswith('wireless.radio0.') for k in old), old
        assert old['wireless.radio2.disabled'] == '1', old
        print('ok: existing user radio section is not overwritten')


if __name__ == '__main__':
    if len(sys.argv) < 3:
        raise SystemExit(f'usage: {sys.argv[0]} OPENWRT_DIR UCODE_COMMAND [ARGS...]')
    run(Path(sys.argv[1]), sys.argv[2:])
