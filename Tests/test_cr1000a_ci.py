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
        self.env = {**os.environ, 'WRT_HASH': '0e31e86879683ed45f4a1896af4aac4de40f4ee6'}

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

    def test_branch_push_builds_the_moca_variant(self):
        workflow = (ROOT / '.github/workflows/CR1000A-6.18.yml').read_text()
        self.assertRegex(workflow, re.compile(r"^\s*WRT_MOCA: \$\{\{ github\.event_name == 'push' \|\| inputs\.MOCA \}\}$", re.M))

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
        workflow = (ROOT / '.github/workflows/CR1000A-6.18.yml').read_text()
        self.assertRegex(workflow, re.compile(r'^\s*WRT_THEME:\s*maofan\s*$', re.M))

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
        ):
            patch = ROOT / f'Patches/CR1000A-6.18/{name}.patch'
            self.assertTrue(patch.is_file(), f'missing {patch}')
            self.assertIn(name, gate_text)
        self.assertIn('test_cr1000a_boot_optimizations.py', gate_text)


if __name__ == '__main__':
    unittest.main()
