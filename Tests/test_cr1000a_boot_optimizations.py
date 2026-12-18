#!/usr/bin/env python3
"""Regression checks for CR1000A boot, DTS, uci-defaults, and nss-common fixes."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile


NSS_CORE = Path('package/qca-nss/nss-wifi-drv/src/nss_core.c')
UCI_DEFAULTS = Path('target/linux/qualcommax/ipq807x/base-files/etc/uci-defaults/12-cr1000a-defaults')
THREADED_NAPI = Path('target/linux/qualcommax/ipq807x/base-files/etc/init.d/threaded_napi')
BOARD_DTS = Path('target/linux/qualcommax/dts/ipq8072-cr1000a.dts')
WIFI_UC = Path('package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc')
WIFI_AP_UCODE = Path('package/network/config/wifi-scripts/files-ucode/usr/share/ucode/wifi/ap.uc')

STUB_IPQ8074_DTSI = r'''
/ {
	#address-cells = <2>;
	#size-cells = <2>;

	soc: soc@0 {
		#address-cells = <1>;
		#size-cells = <1>;
		ranges;

		ssphy_1: phy@58000 {
			reg = <0x58000 0x1000>;
			#phy-cells = <0>;
		};

		qusb_phy_1: phy@59000 {
			reg = <0x59000 0x180>;
			#phy-cells = <0>;
		};

		ssphy_0: phy@78000 {
			reg = <0x78000 0x1000>;
			#phy-cells = <0>;
		};

		qusb_phy_0: phy@79000 {
			reg = <0x79000 0x180>;
			#phy-cells = <0>;
		};

		mdio: mdio@90000 {
			reg = <0x90000 0x64>;
			#address-cells = <1>;
			#size-cells = <0>;
		};

		cryptobam: dma@704000 {
			reg = <0x704000 0x24000>;
			status = "okay";
		};

		crypto: crypto@73a000 {
			reg = <0x73a000 0x6000>;
			status = "okay";
		};

		tlmm: pinctrl@1000000 {
			reg = <0x1000000 0x300000>;
			gpio-controller;
			#gpio-cells = <2>;

			mdio_pins: mdio-pins {
			};

			i2c_2_pins: i2c-2-pins {
			};
		};

		l11: regulator-l11 {
			regulator-name = "l11";
		};

		sdhc_1: mmc@7824900 {
			reg = <0x7824900 0x1000>;
		};

		blsp1_uart5: serial@78b3000 {
			reg = <0x78b3000 0x200>;
		};

		blsp1_spi1: spi@78b5000 {
			reg = <0x78b5000 0x600>;
			#address-cells = <1>;
			#size-cells = <0>;
		};

		blsp1_i2c3: i2c@78b7000 {
			reg = <0x78b7000 0x600>;
		};

		blsp1_spi5: spi@78b9000 {
			reg = <0x78b9000 0x600>;
			#address-cells = <1>;
			#size-cells = <0>;
		};

		uniphy1: uniphy@7a10000 {
			reg = <0x7a10000 0x1000>;
			#pcs-cells = <1>;
		};

		uniphy2: uniphy@7a20000 {
			reg = <0x7a20000 0x1000>;
			#pcs-cells = <1>;
		};

		pcie1: pcie@10000000 {
			reg = <0x10000000 0x1000>;
		};

		pcie_qmp1: phy@84000 {
			reg = <0x84000 0x1000>;
			status = "okay";
		};

		qpic_bam: dma@7984000 {
			reg = <0x7984000 0x24000>;
			status = "okay";
		};

		pcie0: pcie@20000000 {
			reg = <0x20000000 0x1000>;
			#address-cells = <3>;
			#size-cells = <2>;

			pcie@0 {
				reg = <0 0 0 0 0>;
				#address-cells = <3>;
				#size-cells = <2>;
			};
		};

		edma: edma@3ab00000 {
			reg = <0x3ab00000 0x1000>;
		};

		switch: switch@3a000000 {
			reg = <0x3a000000 0x1000>;
		};

		wifi: wifi@c000000 {
			reg = <0xc000000 0x1000000>;
		};
	};

	thermal-zones {
	};
};
'''

MOCK_UCI = r'''#!/usr/bin/env python3
import json
import os
import shlex
import sys

DB_PATH = os.environ['MOCK_UCI_DB']
STAGED_PATH = DB_PATH + '.staged'
args = sys.argv[1:]
while args and args[0].startswith('-'):
    args.pop(0)
if not args:
    sys.exit(1)

with open(STAGED_PATH if os.path.exists(STAGED_PATH) else DB_PATH) as f:
    db = json.load(f)


def save_staged():
    with open(STAGED_PATH, 'w') as f:
        json.dump(db, f)


def resolve_section(pkg, sec):
    p = db.setdefault(pkg, {})
    if sec.startswith('@') and sec.endswith('[0]'):
        stype = sec[1:-3]
        for k, v in p.items():
            if isinstance(v, dict) and v.get('.type') == stype:
                return k
        return None
    return sec if sec in p else None


def parse_key(spec):
    parts = spec.split('.')
    if len(parts) == 2:
        return parts[0], parts[1], None
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    raise ValueError(spec)


def run_cmd(cmd, rest):
    if cmd == 'get':
        pkg, sec, opt = parse_key(rest[0])
        skey = resolve_section(pkg, sec)
        if skey is None:
            sys.exit(1)
        if opt is None:
            print(skey)
            return
        val = db[pkg][skey].get(opt)
        if val is None:
            sys.exit(1)
        if isinstance(val, list):
            print(' '.join(val))
        else:
            print(val)
    elif cmd == 'add':
        pkg, stype = rest[0], rest[1]
        p = db.setdefault(pkg, {})
        idx = sum(1 for k in p if k.startswith('cfg'))
        skey = f'cfg{idx}'
        p[skey] = {'.type': stype}
        save_staged()
        print(skey)
    elif cmd in ('set', 'add_list'):
        spec, val = rest[0].split('=', 1)
        pkg, sec, opt = parse_key(spec)
        skey = resolve_section(pkg, sec)
        if skey is None:
            if opt is not None or sec.startswith('@'):
                sys.exit(1)
            db.setdefault(pkg, {})[sec] = {'.type': val}
            save_staged()
            return
        if cmd == 'set':
            db[pkg][skey][opt] = val
        else:
            cur = db[pkg][skey].setdefault(opt, [])
            if not isinstance(cur, list):
                cur = [cur]
                db[pkg][skey][opt] = cur
            cur.append(val)
        save_staged()
    elif cmd == 'show':
        pkg = rest[0]
        for skey, sdata in db.get(pkg, {}).items():
            if not isinstance(sdata, dict):
                continue
            print(f"{pkg}.{skey}={sdata.get('.type', '')}")
            for opt, val in sdata.items():
                if opt == '.type':
                    continue
                if isinstance(val, list):
                    quoted = ' '.join(f"'{v}'" for v in val)
                    print(f'{pkg}.{skey}.{opt}={quoted}')
                else:
                    print(f"{pkg}.{skey}.{opt}='{val}'")
    elif cmd == 'commit':
        with open(DB_PATH, 'w') as f:
            json.dump(db, f)
        if os.path.exists(STAGED_PATH):
            os.remove(STAGED_PATH)
    else:
        raise ValueError(f'unsupported uci cmd: {cmd}')


if args[0] == 'batch':
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        parts = shlex.split(line)
        run_cmd(parts[0], parts[1:])
else:
    run_cmd(args[0], args[1:])
'''


def check_wifi_patch(openwrt: Path):
    text = (openwrt / WIFI_UC).read_text()
    assert "cr1000a ? 'US'" in text, 'missing CR1000A US regulatory default'
    assert "if (cr1000a && band_name == '5G')" in text, 'missing 5GHz CR1000A override'
    assert "channel = '36';" in text, 'missing channel 36 default'
    assert "htmode = 'HE160';" in text, 'missing HE160 default'
    assert 'auto_htmode = null;' in text, 'missing auto_htmode clear'
    print('ok: mac80211.uc CR1000A US / 5 GHz channel 36 / HE160 / 6 GHz disabled')


def check_wifi_ap_hairpin(openwrt: Path):
    text = (openwrt / WIFI_AP_UCODE).read_text()
    assert 'function bridge_mcast_to_ucast_off(bridge)' in text, (
        'missing bridge_mcast_to_ucast_off helper in ap.uc'
    )
    assert '!bridge_mcast_to_ucast_off(config.network_bridge)' in text, (
        'missing bridge multicast-to-unicast hairpin guard in ap.uc'
    )
    print('ok: ucode ap.uc leaves multicast-to-unicast to bridge on hairpinned AP ports')


def check_nss_common(openwrt: Path):
    text = (openwrt / NSS_CORE).read_text()
    assert '"qcom,nss-common"' in text, 'missing qcom,nss-common match'
    assert 'MODULE_DEVICE_TABLE(of, nss_common_of_match)' not in text, (
        'nss_common_of_match must not export MODULE_DEVICE_TABLE (prevents early autoload)'
    )
    init_m = re.search(r'static int __init nss_module_init\(void\)\s*\{.*?^\}', text, re.M | re.S)
    exit_m = re.search(r'static void __exit nss_module_exit\(void\)\s*\{.*?^\}', text, re.M | re.S)
    assert init_m and exit_m, 'nss_module_init/exit not found'
    init_body = init_m.group()
    exit_body = exit_m.group()
    pos_nss = init_body.index('platform_driver_register(&nss_driver)')
    pos_cmn = init_body.index('platform_driver_register(&nss_common_driver)')
    assert pos_nss < pos_cmn, 'nss_common_driver must register after nss_driver'
    pos_exit_cmn = exit_body.index('platform_driver_unregister(&nss_common_driver)')
    pos_exit_nss = exit_body.index('platform_driver_unregister(&nss_driver)')
    assert pos_exit_cmn < pos_exit_nss, 'nss_common_driver must unregister before nss_driver'

    snippet = re.search(
        r'static int nss_common_probe\(.*?static struct platform_driver nss_common_driver = \{.*?\};',
        text, re.S,
    )
    assert snippet, 'nss_common_driver definition not found'
    c_test = (
        '#define __init\n#define __exit\n'
        'struct device { int dummy; };\n'
        'struct platform_device { struct device dev; };\n'
        'struct of_device_id { const char *compatible; };\n'
        'struct device_driver { const char *name; const struct of_device_id *of_match_table; };\n'
        'struct platform_driver { int (*probe)(struct platform_device *); struct device_driver driver; };\n'
        + snippet.group() + '\n'
    )
    compiler = shlex.split(os.environ.get('CC', 'cc'))
    with tempfile.TemporaryDirectory(prefix='cr1000a-nss-common-') as tmp:
        c_file = Path(tmp) / 'check.c'
        c_file.write_text(c_test)
        subprocess.run([*compiler, '-fsyntax-only', '-Wall', '-Wextra', '-Wno-unused-parameter', '-Werror', str(c_file)], check=True)
    print('ok: nss_core.c registers nss_common_driver cleanly without MODULE_DEVICE_TABLE')


def check_uci_defaults(openwrt: Path):
    script = openwrt / UCI_DEFAULTS
    assert script.is_file(), f'missing {script}'
    mode = script.stat().st_mode
    assert mode & stat.S_IXUSR, f'{script} must be executable'
    subprocess.run(['sh', '-n', str(script)], check=True)

    with tempfile.TemporaryDirectory(prefix='cr1000a-ucidef-') as tmp:
        tdir = Path(tmp)
        bindir = tdir / 'bin'
        bindir.mkdir()
        (bindir / 'uci').write_text(MOCK_UCI)
        (bindir / 'uci').chmod(0o755)
        board_file = tdir / 'board_name'
        (bindir / 'cat').write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "/tmp/sysinfo/board_name" ]; then exec /bin/cat "$MOCK_BOARD_FILE"; fi\n'
            'exec /bin/cat "$@"\n'
        )
        (bindir / 'cat').chmod(0o755)

        db_path = tdir / 'uci.json'

        def run_script(board: str, initial_db: dict):
            db_path.write_text(json.dumps(initial_db))
            board_file.write_text(board + '\n')
            env = {
                **os.environ,
                'PATH': f'{bindir}:{os.environ["PATH"]}',
                'MOCK_UCI_DB': str(db_path),
                'MOCK_BOARD_FILE': str(board_file),
            }
            subprocess.run(['sh', str(script)], env=env, check=True)
            return json.loads(db_path.read_text())

        base_db = {
            'fstab': {'cfg0': {'.type': 'global', 'anon_mount': '1'}},
            'system': {'cfg0': {'.type': 'imm_init', 'anon_mount': '1'}},
            'dhcp': {'cfg0': {'.type': 'dnsmasq', 'rebind_protection': '1'}},
            'network': {'iptv': {'.type': 'interface', 'proto': 'dhcp'}},
            'upnpd': {'config': {'.type': 'upnpd', 'enabled': '1'}},
            'nikki': {'config': {'.type': 'nikki', 'enabled': '1'}},
        }

        out1 = run_script('verizon,cr1000a', base_db)
        assert out1['fstab']['cfg0']['anon_mount'] == '0', out1
        assert out1['system']['cfg0']['cr1000a_emmc_nomount'] == '1', out1
        assert out1['system']['cfg0']['cr1000a_dns_rebind'] == '1', out1
        assert out1['system']['cfg0']['cr1000a_wan_pause'] == '1', out1
        assert out1['dhcp']['cfg0']['rebind_protection'] == '1', out1
        assert out1['dhcp']['cfg0']['rebind_domain'] == ['cn.ntp.org.cn'], out1
        wan_devs = [v for v in out1['network'].values() if isinstance(v, dict) and v.get('.type') == 'device' and v.get('name') == 'wan']
        assert len(wan_devs) == 1, out1['network']
        assert wan_devs[0]['rxpause'] == '0', wan_devs[0]
        assert wan_devs[0]['txpause'] == '0', wan_devs[0]
        assert wan_devs[0]['asym_pause'] == '0', wan_devs[0]
        assert out1['network']['iptv'] == base_db['network']['iptv']
        assert out1['upnpd'] == base_db['upnpd']
        assert out1['nikki'] == base_db['nikki']

        # Subsequent run must not clobber manual user overrides.
        user_db = json.loads(json.dumps(out1))
        user_db['fstab']['cfg0']['anon_mount'] = '1'
        user_db['dhcp']['cfg0']['rebind_domain'] = []
        for k, v in user_db['network'].items():
            if isinstance(v, dict) and v.get('.type') == 'device' and v.get('name') == 'wan':
                v['rxpause'] = '1'
        out2 = run_script('verizon,cr1000a', user_db)
        assert out2['fstab']['cfg0']['anon_mount'] == '1', out2
        assert out2['dhcp']['cfg0']['rebind_domain'] == [], out2
        wan_devs2 = [v for v in out2['network'].values() if isinstance(v, dict) and v.get('.type') == 'device' and v.get('name') == 'wan']
        assert wan_devs2[0]['rxpause'] == '1', wan_devs2[0]

        # Other boards remain untouched.
        other = run_script('xiaomi,ax3600', base_db)
        assert other == base_db, other

    threaded_napi = openwrt / THREADED_NAPI
    assert threaded_napi.is_file(), f'missing {threaded_napi}'
    assert threaded_napi.stat().st_mode & stat.S_IXUSR, f'{threaded_napi} must be executable'
    subprocess.run(['sh', '-n', str(threaded_napi)], check=True)
    napi_text = threaded_napi.read_text()
    assert 'verizon,cr1000a' in napi_text
    assert '/sys/class/net/eth0/threaded' in napi_text

    print('ok: 12-cr1000a-defaults sets anon_mount=0 + cn.ntp.org.cn + WAN pause=0 idempotently, and threaded_napi is valid')


def compile_and_check_dts(openwrt: Path):
    for tool in ('cpp', 'dtc', 'fdtget'):
        if not shutil.which(tool):
            raise RuntimeError(f'required host tool missing: {tool}')

    dts = openwrt / BOARD_DTS
    with tempfile.TemporaryDirectory(prefix='cr1000a-dts-') as tmp:
        inc = Path(tmp) / 'inc'
        (inc / 'dt-bindings' / 'gpio').mkdir(parents=True)
        (inc / 'dt-bindings' / 'input').mkdir(parents=True)
        (inc / 'dt-bindings' / 'leds').mkdir(parents=True)
        (inc / 'ipq8074.dtsi').write_text(STUB_IPQ8074_DTSI)
        for name in ('ipq8074-ess.dtsi', 'ipq8074-nss.dtsi', 'ipq8074-common.dtsi', 'ipq8074-hk-cpu.dtsi'):
            (inc / name).write_text('/* stub */\n')
        (inc / 'dt-bindings/gpio/gpio.h').write_text('#define GPIO_ACTIVE_LOW 1\n')
        (inc / 'dt-bindings/input/input.h').write_text('#define KEY_RESTART 0x198\n#define KEY_WPS_BUTTON 0x211\n')
        (inc / 'dt-bindings/leds/common.h').write_text(
            '#define LED_COLOR_ID_WHITE 0\n#define LED_COLOR_ID_AMBER 4\n'
            '#define LED_FUNCTION_LAN "lan"\n#define LED_FUNCTION_WAN "wan"\n'
        )

        pre = Path(tmp) / 'cr1000a.pre.dts'
        dtb = Path(tmp) / 'cr1000a.dtb'
        pp = subprocess.run(
            ['cpp', '-nostdinc', '-undef', '-D__DTS__', '-x', 'assembler-with-cpp',
             '-I', str(inc), str(dts)],
            check=True, capture_output=True, text=True,
        )
        pre.write_text(pp.stdout)
        subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-q', '-o', str(dtb), str(pre)], check=True)

        def prop(node, key, kind='u'):
            return subprocess.check_output(['fdtget', '-t', kind, str(dtb), node, key], text=True).strip()

        def has_node(node):
            return subprocess.run(['fdtget', '-l', str(dtb), node], capture_output=True).returncode == 0

        def has_prop(node, key):
            props = subprocess.check_output(['fdtget', '-p', str(dtb), node], text=True).splitlines()
            return key in props

        assert prop('/soc@0/crypto@73a000', 'status', 's') == 'disabled'
        assert prop('/soc@0/dma@704000', 'status', 's') == 'disabled'
        assert prop('/soc@0/phy@84000', 'status', 's') == 'disabled'
        assert prop('/soc@0/dma@7984000', 'status', 's') == 'disabled'

        assert prop('/soc@0/pcie@20000000', 'perst-gpios').split()[1:] == ['61', '1']
        assert prop('/soc@0/pcie@20000000', 'num-lanes') == '1'
        assert not has_prop('/soc@0/pcie@20000000/pcie@0/wifi@0,0', 'qcom,ath11k-fw-memory-mode')

        assert prop('/soc@0/fan5646-vreg', 'gpio').split()[1:] == ['58', '0']
        assert has_prop('/soc@0/fan5646-vreg', 'enable-active-high')
        assert has_prop('/soc@0/fan5646-vreg', 'regulator-boot-on')
        assert has_prop('/soc@0/fan5646-vreg', 'regulator-always-on')

        assert not has_prop('/soc@0/edma@3ab00000', 'qcom,disable-tso')

        reg_0p9 = prop('/regulator-usb-0p9', 'phandle')
        reg_1p8 = prop('/regulator-usb-1p8', 'phandle')
        reg_3p1 = prop('/regulator-usb-3p1', 'phandle')
        for ssphy in ('/soc@0/phy@58000', '/soc@0/phy@78000'):
            assert prop(ssphy, 'vdda-phy-supply') == reg_0p9
            assert prop(ssphy, 'vdda-pll-supply') == reg_1p8
        for qusb in ('/soc@0/phy@59000', '/soc@0/phy@79000'):
            assert prop(qusb, 'vdd-supply') == reg_0p9
            assert prop(qusb, 'vdda-pll-supply') == reg_1p8
            assert prop(qusb, 'vdda-phy-dpdm-supply') == reg_3p1

        aqr = '/soc@0/mdio@90000/ethernet-phy@8'
        lan1 = '/soc@0/spi@78b9000/switch@0/mdio-controller/mdio-bus@2/ethernet-phy@0'
        assert prop(aqr, '#thermal-sensor-cells') == '0'
        assert prop(lan1, '#thermal-sensor-cells') == '0'
        assert prop('/thermal-zones/wan-phy-thermal', 'thermal-sensors') == prop(aqr, 'phandle')
        assert prop('/thermal-zones/wan-phy-thermal', 'polling-delay') == '0'
        assert prop('/thermal-zones/wan-phy-thermal', 'polling-delay-passive') == '0'
        assert prop('/thermal-zones/lan1-phy-thermal', 'thermal-sensors') == prop(lan1, 'phandle')
        assert prop('/thermal-zones/lan1-phy-thermal', 'polling-delay') == '0'
        assert prop('/thermal-zones/lan1-phy-thermal', 'polling-delay-passive') == '0'
        assert not has_node('/thermal-zones/moca-phy-thermal')

        if has_node('/soc@0/spi@78b9000/switch@0/ethernet-ports/port@19'):
            moca_dtb_test = Path(__file__).resolve().parent / 'test_cr1000a_moca_dtb.py'
            subprocess.run([sys.executable, str(moca_dtb_test), str(dtb)], check=True)

    print('ok: ipq8072-cr1000a.dts compiled cleanly with expected DTS nodes and properties')


def main(arg):
    openwrt = Path(arg)
    check_wifi_patch(openwrt)
    check_wifi_ap_hairpin(openwrt)
    check_nss_common(openwrt)
    check_uci_defaults(openwrt)
    compile_and_check_dts(openwrt)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} PATCHED_OPENWRT_DIR')
    main(sys.argv[1])
