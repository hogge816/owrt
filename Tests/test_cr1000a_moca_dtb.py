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
    moca = ports + '/port@19'
    lane = lanes + '/serdes@7'
    assert prop(moca, 'reg') == '25'
    assert prop(moca, 'label', 's') == 'moca'
    assert prop(moca, 'phy-mode', 's') == '2500base-x'
    assert prop(moca, 'phy-handle') == prop(phy, 'phandle')
    assert prop(moca, 'pcs-handle') == prop(lane, 'phandle') + ' 0'
    assert prop(phy, 'reset-gpios').split()[1:] == ['56', '1']
    assert prop(phy, 'reset-assert-us') == '5000'
    assert prop(phy, 'reset-deassert-us') == '50000'
    for child in children(lanes):
        props = subprocess.check_output(['fdtget', '-p', dtb, lanes + '/' + child], text=True).splitlines()
        assert ('realtek,hisgmii' in props) == (child == 'serdes@7')
    for node, expected in [('port@8', 'usxgmii'), ('port@14', '2500base-x'),
                           ('port@18', '2500base-x'), ('port@1b', '10gbase-r')]:
        assert prop(ports + '/' + node, 'phy-mode', 's') == expected
    print('ok: MoCA phandles, GPIO56/reset timing, lane-7-only HSGMII, existing Ethernet modes')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} ipq8072-cr1000a.dtb')
    check(sys.argv[1])
