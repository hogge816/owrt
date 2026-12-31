#!/usr/bin/env python3
"""Offline checks for the CR1000A build gate (not a firmware build)."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import re


ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / 'Scripts/CR1000A-6.18.sh'
SEED = ROOT / 'Config/CR1000A-6.18-WIFI-YES.txt'
MOCA_SEED = ROOT / 'Config/CR1000A-6.18-MOCA.txt'


class ConfigGateTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.source = Path(self.scratch.name)
        self.seed = SEED.read_text()
        self.moca_seed = MOCA_SEED.read_text()
        self.kconfig = self.source / '.config'
        self.env = {**os.environ, 'WRT_HASH': '0205d9773b02b37bbb35f36cf2e26c7933756de3'}

    def gate(self, action, *args):
        return subprocess.run(['bash', str(GATE), action, str(self.source), *args],
                              env=self.env, capture_output=True, text=True)

    def test_accepts_resolved_single_device_with_nss(self):
        self.kconfig.write_text(self.seed)
        result = self.gate('config')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_second_device(self):
        self.kconfig.write_text(self.seed + 'CONFIG_TARGET_DEVICE_qualcommax_ipq807x_DEVICE_redmi_ax6=y\n')
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('only the CR1000A', result.stderr)

    def test_rejects_config_dropped_nss(self):
        self.kconfig.write_text(self.seed.replace('CONFIG_ATH11K_NSS_WIFI=y', '# CONFIG_ATH11K_NSS_WIFI is not set'))
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_ATH11K_NSS_WIFI=y', result.stderr)

    def test_config_only_collects_no_firmware(self):
        self.kconfig.write_text(self.seed)
        result = self.gate('collect', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.source / 'upload'
        self.assertEqual({p.name for p in out.iterdir()}, {'resolved.config', 'source.txt', 'sha256sums'})
        self.assertEqual((out / 'resolved.config').read_text(), self.seed)
        self.assertIn(self.env['WRT_HASH'], (out / 'source.txt').read_text())
        subprocess.run(['sha256sum', '-c', 'sha256sums'], cwd=out, check=True,
                       capture_output=True)

    def test_build_collect_fails_without_real_image(self):
        self.kconfig.write_text(self.seed)
        result = self.gate('collect', 'false')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('exactly one CR1000A sysupgrade', result.stderr)

    def test_moca_config_accepts_all_required_packages(self):
        self.kconfig.write_text(self.seed + self.moca_seed)
        result = self.gate('config', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_moca_config_rejects_dropped_package(self):
        dropped = self.moca_seed.replace('CONFIG_PACKAGE_luci-app-moca=y',
                                         '# CONFIG_PACKAGE_luci-app-moca is not set')
        self.kconfig.write_text(self.seed + dropped)
        result = self.gate('config', 'true')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_PACKAGE_luci-app-moca=y', result.stderr)

    def test_moca_collect_records_pinned_revisions(self):
        self.kconfig.write_text(self.seed + self.moca_seed)
        result = self.gate('collect', 'true', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)
        source_txt = (self.source / 'upload/source.txt').read_text()
        self.assertIn('moca=true', source_txt)
        self.assertIn('mxl371x=cea457325c9d0f0b3057092e32e6a084e67fec73', source_txt)
        self.assertIn('luci-app-moca=3e58e6f0ac7682ad7d0df5526ac52ac0ebe5bc70', source_txt)

    def test_manual_release_workflow_defaults_to_moca(self):
        workflow = (ROOT / '.github/workflows/CR1000A-6.18.yml').read_text()
        self.assertNotRegex(workflow, re.compile(r'^\s*push:\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*workflow_dispatch:\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*permissions:\s*write-all\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*MOCA:\s*\n(?:\s+.*\n)*?\s+default:\s*true\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*RECOVERY:\s*\n(?:\s+.*\n)*?\s+default:\s*false\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*SOURCE_REV:\s*\n(?:\s+.*\n)*?\s+default:\s*\x27\x27\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*WRT_SOURCE_REV:\s*\$\{\{\s*inputs\.SOURCE_REV\s*\}\}\s*$', re.M))
        self.assertNotRegex(workflow, re.compile(r'\b[0-9a-f]{40}\b'))
        self.assertRegex(workflow, re.compile(r'^\s*WRT_ARTIFACT_ONLY:\s*\$\{\{\s*inputs\.TEST\s*\|\|\s*inputs\.RECOVERY\s*\|\|\s*false\s*\}\}\s*$', re.M))
        self.assertRegex(workflow, re.compile(r'^\s*WRT_MOCA:\s*\$\{\{\s*!inputs\.RECOVERY\s*&&\s*inputs\.MOCA\s*\}\}\s*$', re.M))

    def test_recovery_config_and_collect_checks(self):
        recovery_seed = (ROOT / 'Config/CR1000A-6.18-RECOVERY.txt').read_text()
        self.env['WRT_CONFIG'] = 'CR1000A-6.18-RECOVERY'
        self.kconfig.write_text(recovery_seed)
        result = self.gate('config')
        self.assertEqual(result.returncode, 0, result.stderr)

        self.kconfig.write_text(recovery_seed + 'CONFIG_TARGET_MULTI_PROFILE=y\n')
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_TARGET_MULTI_PROFILE=y', result.stderr)

        self.kconfig.write_text(recovery_seed + 'CONFIG_PACKAGE_kmod-nss-wifi-drv=y\n')
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_PACKAGE_kmod-nss-wifi-drv=y', result.stderr)

        dropped_dsa = recovery_seed.replace(
            'CONFIG_PACKAGE_kmod-dsa-rtl9303-spi=y',
            '# CONFIG_PACKAGE_kmod-dsa-rtl9303-spi is not set',
        )
        self.kconfig.write_text(dropped_dsa)
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_PACKAGE_kmod-dsa-rtl9303-spi=y', result.stderr)

        self.kconfig.write_text(recovery_seed)
        result = self.gate('collect', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.source / 'upload'
        self.assertIn('recovery=true', (out / 'source.txt').read_text())
        subprocess.run(['sha256sum', '-c', 'sha256sums'], cwd=out, check=True, capture_output=True)

        def clear_upload():
            if out.exists():
                for p in out.iterdir():
                    p.unlink()
                out.rmdir()

        target = self.source / 'bin/targets/qualcommax/ipq807x'
        target.mkdir(parents=True, exist_ok=True)
        clear_upload()
        result = self.gate('collect', 'false')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('initramfs recovery FIT', result.stderr)

        clear_upload()
        fit = target / 'immortalwrt-qualcommax-ipq807x-verizon_cr1000a-initramfs-uImage.itb'
        fit.write_bytes(b'\x00' * (20 * 1024 * 1024 + 1))
        result = self.gate('collect', 'false')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('20 MiB limit', result.stderr)

        clear_upload()
        fit.write_bytes(b'not-a-fit' * 200)
        result = self.gate('collect', 'false')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bad FDT magic', result.stderr)

    def test_settings_sh_bootstrap_theme_skips_config_package(self):
        for rel in (
            'feeds/luci/collections/luci/Makefile',
            'feeds/luci/modules/luci-mod-system/flash.js',
            'feeds/luci/modules/luci-mod-status/10_system.js',
            'package/base-files/files/bin/config_generate',
        ):
            path = self.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('placeholder\n')
        env = {
            **self.env,
            'WRT_CONFIG': 'CR1000A-6.18-RECOVERY',
            'WRT_THEME': 'bootstrap',
            'WRT_IP': '192.168.10.1',
            'WRT_NAME': 'CR1000A',
            'WRT_MARK': 'hogge816',
            'WRT_DATE': '26.12.31',
            'WRT_TARGET': 'qualcommax',
            'WRT_WIFI': 'none',
            'GITHUB_WORKSPACE': '/nonexistent',
        }
        result = subprocess.run(
            ['bash', str(ROOT / 'Scripts/Settings.sh')],
            cwd=self.source,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = self.kconfig.read_text()
        self.assertIn('CONFIG_PACKAGE_luci-theme-bootstrap=y\n', cfg)
        self.assertNotIn('luci-app-bootstrap-config', cfg)

    def test_collect_validates_hash_and_optional_source_rev(self):
        self.kconfig.write_text(self.seed)
        other_sha = '1' * 40
        self.env['WRT_HASH'] = other_sha
        result = self.gate('collect', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)

        self.env['WRT_HASH'] = 'not-a-sha'
        result = self.gate('collect', 'true')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing or invalid CI source revision', result.stderr)

        self.env['WRT_HASH'] = other_sha
        self.env['WRT_SOURCE_REV'] = '2' * 40
        result = self.gate('collect', 'true')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unexpected CI source revision', result.stderr)

    def test_gate_auto_detects_6_18_point_release(self):
        gate_text = GATE.read_text()
        self.assertNotIn('source_rev=', gate_text)
        self.assertNotRegex(gate_text, re.compile(r'6\.18\.(67|68)'))
        self.assertNotRegex(gate_text, re.compile(r'LINUX_VERSION-6\.18 = \.[0-9]+'))

        (self.source / 'target/linux/qualcommax').mkdir(parents=True)
        (self.source / 'target/linux/generic').mkdir(parents=True)
        makefile = self.source / 'target/linux/qualcommax/Makefile'
        kfile = self.source / 'target/linux/generic/kernel-6.18'
        subprocess.run(['git', 'init', '-q'], cwd=self.source, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.source, check=True)
        subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=self.source, check=True)
        makefile.write_text('KERNEL_PATCHVER:=6.18\n')
        kfile.write_text('LINUX_VERSION-6.18 = .99\n')
        subprocess.run(['git', 'add', '-A'], cwd=self.source, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'init'], cwd=self.source, check=True)

        result = self.gate('apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('unexpected qualcommax kernel series', result.stderr)
        self.assertNotIn('unexpected kernel point release', result.stderr)
        self.assertNotIn('unexpected OpenWrt source revision', result.stderr)

        kfile.write_text('LINUX_VERSION-6.18 = .invalid\n')
        result = self.gate('apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unexpected kernel point release', result.stderr)

        kfile.write_text('LINUX_VERSION-6.18 = .99\n')
        makefile.write_text('KERNEL_PATCHVER:=6.12\n')
        result = self.gate('apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unexpected qualcommax kernel series', result.stderr)

    def test_wrt_core_pins_ubuntu24_and_collects_before_release(self):
        core = (ROOT / '.github/workflows/WRT-CORE.yml').read_text()
        self.assertRegex(core, re.compile(r'^\s*WRT_RUNNER:\s*\n\s*required:\s*false\s*\n\s*default:\s*ubuntu-24\.04\s*$', re.M))
        collect_pos = core.find('- name: Verify and collect CR1000A output')
        release_pos = core.find('- name: Release Firmware')
        self.assertNotEqual(collect_pos, -1)
        self.assertNotEqual(release_pos, -1)
        self.assertLess(collect_pos, release_pos)

    def test_moca_packages_only_in_opt_in_seed(self):
        overlap = set(self.seed.splitlines()) & set(self.moca_seed.splitlines())
        self.assertFalse({line for line in overlap if line.startswith('CONFIG_PACKAGE_')})

    def test_vantage_requires_dashboard_and_records_pin(self):
        self.env['WRT_THEME'] = 'vantage'
        theme = self.seed + 'CONFIG_PACKAGE_luci-theme-vantage=y\n'
        self.kconfig.write_text(theme)
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_PACKAGE_luci-app-vantage=y', result.stderr)

        self.kconfig.write_text(theme + 'CONFIG_PACKAGE_luci-app-vantage=y\n')
        result = self.gate('collect', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('vantage=c17fd6bc6369f9ba9a4d917eeaf8e1c909ddef78',
                      (self.source / 'upload/source.txt').read_text())

    def test_maofan_requires_packages_and_records_pin(self):
        self.env['WRT_THEME'] = 'maofan'
        partial = (
            self.seed
            + 'CONFIG_PACKAGE_luci-theme-maofan=y\n'
            + 'CONFIG_PACKAGE_luci-app-maofan=y\n'
            + 'CONFIG_PACKAGE_maofan-data=y\n'
        )
        self.kconfig.write_text(partial)
        result = self.gate('config')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CONFIG_PACKAGE_maofan-stun=y', result.stderr)

        self.kconfig.write_text(partial + 'CONFIG_PACKAGE_maofan-stun=y\n')
        result = self.gate('collect', 'true')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('maofan=89b5af1e742555a44489b7154c128337ea28db13',
                      (self.source / 'upload/source.txt').read_text())

    def test_workflow_uses_maofan_theme(self):
        for name in (
            'CR1000A-6.18.yml',
            'QCA-ALL.yml',
            'QCB-ALL.yml',
            'MTK-ALL.yml',
            'OWRT-ALL.yml',
            'WRT-TEST.yml',
        ):
            workflow = (ROOT / '.github/workflows' / name).read_text()
            self.assertRegex(workflow, re.compile(r'^\s*WRT_THEME:\s*maofan\s*$', re.M), name)

    def test_settings_sh_enables_maofan_for_all_configs(self):
        for rel in (
            'feeds/luci/collections/luci/Makefile',
            'feeds/luci/modules/luci-mod-system/flash.js',
            'feeds/luci/modules/luci-mod-status/10_system.js',
            'package/base-files/files/bin/config_generate',
            'package/luci-theme-maofan/packages/luci-theme-maofan/root/etc/uci-defaults/30-luci-theme-maofan',
        ):
            path = self.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('placeholder\n')
        env = {
            **self.env,
            'WRT_CONFIG': 'IPQ807X-WIFI-YES',
            'WRT_THEME': 'maofan',
            'WRT_IP': '192.168.10.1',
            'WRT_NAME': 'OWRT',
            'WRT_MARK': 'hogge816',
            'WRT_DATE': '26.12.15',
            'WRT_TARGET': 'qualcommax',
            'WRT_WIFI': 'WIFI-YES',
            'GITHUB_WORKSPACE': '/nonexistent',
        }
        result = subprocess.run(
            ['bash', str(ROOT / 'Scripts/Settings.sh')],
            cwd=self.source,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = self.kconfig.read_text()
        for pkg in (
            'luci-theme-maofan',
            'luci-app-maofan',
            'maofan-data',
            'maofan-stun',
        ):
            self.assertIn(f'CONFIG_PACKAGE_{pkg}=y\n', cfg)
        self.assertNotIn('luci-app-maofan-config', cfg)
        defaults = self.source / 'package/luci-theme-maofan/packages/luci-theme-maofan/root/etc/uci-defaults/30-luci-theme-maofan'
        defaults_text = defaults.read_text()
        self.assertTrue(defaults_text.startswith('#!/bin/sh\n'))
        self.assertIn('luci.main.mediaurlbase=/luci-static/maofan', defaults_text)
        self.assertTrue(os.access(defaults, os.X_OK))

    def test_moca_includes_external_mdio_patch(self):
        patch = ROOT / 'Patches/CR1000A-6.18/experimental/moca-rtl9303-external-mdio.patch'
        self.assertTrue(patch.is_file())
        gate_text = GATE.read_text()
        self.assertIn('moca-rtl9303-external-mdio', gate_text)
        self.assertIn('test_cr1000a_rtl9303_mdio.py', gate_text)

    def test_stage1_includes_boot_optimization_patches(self):
        gate_text = GATE.read_text()
        for name in (
            '003-cr1000a-dts-boot-cleanups',
            '004-nss-common-sync-state',
            '005-cr1000a-boot-defaults',
            '006-wifi-ap-bridge-mcast-ucast',
            '007-ath11k-srng-cache-clean',
            '008-flowtable-final-stats-sync',
        ):
            patch = ROOT / f'Patches/CR1000A-6.18/{name}.patch'
            self.assertTrue(patch.is_file(), f'missing {patch}')
            self.assertIn(name, gate_text)
        self.assertFalse((ROOT / 'Patches/CR1000A-6.18/006-wifi-ucode-reg-txpower.patch').exists())
        self.assertFalse((ROOT / 'Patches/CR1000A-6.18/007-rtl9303-svl-fid.patch').exists())
        self.assertIn('test_cr1000a_boot_optimizations.py', gate_text)

    def test_pr28166_stage1_patches_apply_and_skip_when_upstreamed(self):
        gate_text = GATE.read_text()
        self.assertIn('dma_sync_single_for_device.*ring_base_paddr', gate_text)
        self.assertIn('flow_offload_stats_sync', gate_text)
        subprocess.run(['git', 'init', '-q'], cwd=self.source, check=True)
        for name, expected in (
            (
                '007-ath11k-srng-cache-clean.patch',
                'package/kernel/mac80211/patches/ath11k/1005-wifi-ath11k-clean-the-cache-of-a-ring-before-the-device-writes-to-it.patch',
            ),
            (
                '008-flowtable-final-stats-sync.patch',
                'target/linux/generic/pending-6.18/719-netfilter-flowtable-count-what-a-flow-has-forwarded-last.patch',
            ),
        ):
            patch = ROOT / 'Patches/CR1000A-6.18' / name
            subprocess.run(['git', 'apply', '--check', str(patch)], cwd=self.source, check=True)
            subprocess.run(['git', 'apply', str(patch)], cwd=self.source, check=True)
            self.assertTrue((self.source / expected).is_file(), f'missing {expected}')


if __name__ == '__main__':
    unittest.main()
