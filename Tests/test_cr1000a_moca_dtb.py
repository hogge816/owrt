#!/usr/bin/env python3
"""Check the MoCA probe DTB without a live router (requires fdtget)."""
import subprocess
import sys


def check(dtb):
    def prop(node, key, kind='u'):
        return subprocess.check_output(['fdtget', '-t', kind, dtb, node, key], text=True).strip()

    def children(node):
        return subprocess.check_output(['fdtget', '-l', dtb, node], text=True).splitlines()

    def nodes(node='/'):
        yield node
        for child in children(node):
            yield from nodes(node.rstrip('/') + '/' + child)

    names = list(nodes())

    def find(suffix):
        matches = [name for name in names if name.endswith(suffix)]
        if len(matches) != 1:
            raise ValueError(f'Expected one node matching {suffix}, found {matches}')
        return matches[0]

    ports = find('/switch@0/ethernet-ports')
    lanes = find('/switch@0/pcs')
    phy = find('/ethernet-phy@f')
    base_mac = find('/nvmem-layout/baseMAC')
    aqr = find('/mdio@90000/ethernet-phy@8')
    lan1 = find('/mdio-bus@2/ethernet-phy@0')
    wan_tz = find('/thermal-zones/wan-phy-thermal')
    lan1_tz = find('/thermal-zones/lan1-phy-thermal')
    reg_0p9 = find('/regulator-usb-0p9')
    reg_1p8 = find('/regulator-usb-1p8')
    reg_3p1 = find('/regulator-usb-3p1')
    moca = ports + '/port@19'
    lane = lanes + '/serdes@7'
    assert prop(moca, 'reg') == '25'
    assert prop(moca, 'label', 's') == 'moca'
    assert prop(moca, 'phy-mode', 's') == '2500base-x'
    assert prop(moca, 'phy-handle') == prop(phy, 'phandle')
    assert prop(moca, 'pcs-handle') == prop(lane, 'phandle') + ' 0'
    assert prop(phy, 'nvmem-cells') == prop(base_mac, 'phandle') + ' 5'
    assert prop(phy, 'nvmem-cell-names', 's') == 'mac-address'
    assert prop(phy, 'reset-gpios').split()[1:] == ['56', '1']
    assert prop(phy, 'reset-assert-us') == '5000'
    assert prop(phy, 'reset-deassert-us') == '50000'
    for child in children(lanes):
        props = subprocess.check_output(['fdtget', '-p', dtb, lanes + '/' + child], text=True).splitlines()
        assert ('realtek,hisgmii' in props) == (child == 'serdes@7')
    for node, expected in [('port@8', 'usxgmii'), ('port@14', '2500base-x'),
                           ('port@18', '2500base-x'), ('port@1b', '10gbase-r')]:
        assert prop(ports + '/' + node, 'phy-mode', 's') == expected
    assert prop(find('/crypto@73a000'), 'status', 's') == 'disabled'
    for bam in ('/dma@704000',):
        if any(n.endswith(bam) for n in names):
            assert prop(find(bam), 'status', 's') == 'disabled'
    assert prop(aqr, '#thermal-sensor-cells') == '0'
    assert prop(lan1, '#thermal-sensor-cells') == '0'
    for tz, sensor in ((wan_tz, aqr), (lan1_tz, lan1)):
        assert prop(tz, 'thermal-sensors') == prop(sensor, 'phandle')
        assert prop(tz, 'polling-delay') == '0'
        assert prop(tz, 'polling-delay-passive') == '0'
    for ssphy in ('/phy@58000', '/phy@78000'):
        node = find(ssphy)
        assert prop(node, 'vdda-phy-supply') == prop(reg_0p9, 'phandle')
        assert prop(node, 'vdda-pll-supply') == prop(reg_1p8, 'phandle')
    for qusb in ('/phy@59000', '/phy@79000'):
        node = find(qusb)
        assert prop(node, 'vdd-supply') == prop(reg_0p9, 'phandle')
        assert prop(node, 'vdda-pll-supply') == prop(reg_1p8, 'phandle')
        assert prop(node, 'vdda-phy-dpdm-supply') == prop(reg_3p1, 'phandle')
    pcie0 = find('/pcie@20000000')
    qcn9074 = find('/pcie@20000000/pcie@0/wifi@0,0')
    fan5646_vreg = find('/fan5646-vreg')
    edma = find('/edma@3ab00000')
    assert prop(pcie0, 'perst-gpios').split()[1:] == ['61', '1']
    assert prop(pcie0, 'num-lanes') == '1'
    pcie0_wifi_props = subprocess.check_output(['fdtget', '-p', dtb, qcn9074], text=True).splitlines()
    assert 'qcom,ath11k-fw-memory-mode' not in pcie0_wifi_props
    assert prop(fan5646_vreg, 'gpio').split()[1:] == ['58', '0']
    edma_props = subprocess.check_output(['fdtget', '-p', dtb, edma], text=True).splitlines()
    assert 'qcom,disable-tso' not in edma_props
    print('ok: MoCA phandles/NVMEM MAC, GPIO56/reset timing, lane-7-only HSGMII, DTS cleanups')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} ipq8072-cr1000a.dtb')
    check(sys.argv[1])
