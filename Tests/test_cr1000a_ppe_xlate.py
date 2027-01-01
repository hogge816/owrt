#!/usr/bin/env python3
"""Static, DTB, and host C unit tests for the CR1000A ppe-xlate (PR #28166) port."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile


def check_source(root: Path) -> None:
    # 1. Tag driver value must not collide with QCA_ETYPE (35) and must run after 0955.
    p753 = root / 'target/linux/qualcommax/patches-6.18/0990-net-dsa-add-rtl9303-8021ad-tag-driver.patch'
    txt753 = p753.read_text()
    assert 'DSA_TAG_PROTO_RTL9303_8021AD_VALUE\t36' in txt753, '0990 must use value 36'
    assert '35' not in txt753.split('--- a/net/dsa/Kconfig')[0].split('RTL9303_8021AD_VALUE')[1][:4]

    for rel in (
        'target/linux/qualcommax/patches-6.18/0991-net-dsa-expose-symmetric-conduit-vlan.patch',
        'target/linux/qualcommax/patches-6.18/0992-net-dsa-rtl9303-track-port-forwarding-offload.patch',
        'target/linux/generic/pending-6.18/809-03-nvmem-layouts-u-boot-env-decode-mac-base.patch',
        'target/linux/generic/pending-6.18/809-04-nvmem-layouts-reject-invalid-mac-base-addresses.patch',
        'target/linux/qualcommax/base-files/lib/upgrade/api-verizon.sh',
        'target/linux/qualcommax/dts/ipq8072-cr1000a.dts',
        'target/linux/qualcommax/ipq807x/base-files/etc/uci-defaults/12-cr1000a-defaults',
    ):
        assert (root / rel).is_file(), f'missing {rel}'

    assert 'CONFIG_BLOCK_NOTIFIERS=y' in (root / 'target/linux/qualcommax/ipq807x/config-default').read_text().splitlines(), \
        'ipq807x/config-default must enable CONFIG_BLOCK_NOTIFIERS=y for 0:APPSBLENV'
    assert 'CONFIG_NVMEM_BLOCK=y' in (root / 'target/linux/qualcommax/ipq807x/config-default').read_text().splitlines(), \
        'ipq807x/config-default must enable CONFIG_NVMEM_BLOCK=y for 0:APPSBLENV'
    assert (root / 'package/firmware/ipq-wifi/src/board-verizon_cr1000a.ipq8074').is_file(), \
        'CR1000A IPQ8074 BDF must be in ipq-wifi/src/ (Build/Prepare/Default ignores files/)'
    assert (root / 'package/firmware/ipq-wifi/src/board-verizon_cr1000a.qcn9074').is_file(), \
        'CR1000A QCN9074 BDF must be in ipq-wifi/src/ (Build/Prepare/Default ignores files/)'
    assert not (root / 'package/firmware/ipq-wifi/files/board-verizon_cr1000a.ipq8074').exists(), \
        'unexpected stale CR1000A BDF in ipq-wifi/files/'

    # 2. ppe_v1 RTL9303 cascade & RX ordering invariants.
    ppe = root / 'target/linux/qualcommax/files/drivers/net/ethernet/qualcomm/ppe_v1'
    l2h = (ppe / 'ppe_l2.h').read_text()
    l2c = (ppe / 'ppe_l2.c').read_text()
    flc = (ppe / 'ppe_flow.c').read_text()
    swc = (ppe / 'ppe_switchdev.c').read_text()
    rxc = (ppe / 'ppe_edma_rx.c').read_text()

    assert 'ppe_rtl9303_rx_vid' in l2h and 'ppe_rtl9303_tx_vid' in l2h
    assert 'u16 s_vid;' in l2h and 'u16 tx_s_vid;' in l2h
    assert 'dsa_port_from_netdev' in l2c, 'must use exported dsa_port_from_netdev()'
    assert 'dsa_user_to_port' not in l2c, 'must not use internal dsa_user_to_port()'
    assert 'PPE_XLT_VID_DEL' not in l2c.split('static void ppe_l2_dsa_apply')[1].split('/* Interfaces of other devices */')[0], \
        'DSA XLT rule must preserve 0xe.. S-tag for tag_rtl9303_8021ad'
    assert 'ppe_l2_dsa_end' in flc and '.s_fmt = !!s->out.tx_s_vid' in flc
    assert 'ppe_flow_entered_svid' in flc and 'entered_svid' in flc
    assert 'NETDEV_UNREGISTER' in swc and 'ppe_l2_dsa_leave' in swc
    assert 'ppe_flow_entered_svid' in rxc and 'ETH_P_8021AD' in rxc
    assert 'if (q->lane_count)\n\t\t\t\t\tppe_rx_lanes_flush(q);' in rxc, \
        'missing lane-vs-stack RX order flush'
    assert '#include <linux/unaligned.h>' in rxc

    # 3. DTS invariants (no legacy &edma node, pcie0 PERST=61, panic=10).
    dts = (root / 'target/linux/qualcommax/dts/ipq8072-cr1000a.dts').read_text()
    assert '&edma' not in dts, 'ppe_v1 has no &edma node'
    assert '#include "pmp8074.dtsi"' in dts
    assert '#include "ipq8074-ess.dtsi"' in dts
    assert 'perst-gpios = <&tlmm 61 GPIO_ACTIVE_LOW>;' in dts
    assert 'qcom,ath11k-fw-memory-mode' not in dts
    assert 'panic=10' in dts
    assert 'pcs-handle = <&uniphy1 0>;' in dts and 'pcs-handle = <&uniphy2 0>;' in dts

    # 4. Wi-Fi & boot defaults (no threaded_napi for eth0).
    assert not (root / 'target/linux/qualcommax/ipq807x/base-files/etc/init.d/threaded_napi').exists()
    uc = (root / 'package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc').read_text()
    assert 'verizon,cr1000a' in uc and "band_name == '6g' ? 1 : 0" in uc
    uci = (root / 'target/linux/qualcommax/ipq807x/base-files/etc/uci-defaults/12-cr1000a-defaults').read_text()
    assert "flow_offloading_hw='1'" in uci and "anon_mount='0'" in uci and 'cr1000a_wan_pause' in uci

    # 5. Stage 2 diagnostic (plan B): pstore_blk on oops partition + early boot log.
    cfg_lines = (root / 'target/linux/qualcommax/ipq807x/config-default').read_text().splitlines()
    for symbol in (
        'CONFIG_PSTORE=y',
        'CONFIG_PSTORE_CONSOLE=y',
        'CONFIG_PSTORE_BLK=y',
        'CONFIG_PSTORE_BLK_BLKDEV="/dev/mmcblk0p27"',
        'CONFIG_PSTORE_BLK_MAX_REASON=2',
        '# CONFIG_PANIC_ON_OOPS is not set',
    ):
        assert symbol in cfg_lines, f'ipq807x/config-default must enable {symbol}'
    assert 'pstore_blk.best_effort=1' in dts and 'pstore_blk.blkdev=/dev/mmcblk0p27' in dts
    assert (root / 'target/linux/qualcommax/ipq807x/base-files/etc/init.d/stage2-diag').is_file(), \
        'missing early stage2 diagnostic logger'
    assert (root / 'target/linux/qualcommax/ipq807x/base-files/usr/share/stage2-diag.sh').is_file(), \
        'missing stage2 diagnostic snapshot helper'
    p0993 = root / 'target/linux/qualcommax/patches-6.18/0993-pstore-blk-wait-for-block-device.patch'
    assert 'early_lookup_bdev(blkdev, &dev)' in p0993.read_text(), \
        '0993 must wait for the oops block device before pstore_blk registers'

    # 6. RTL822x PHY entries that call rtl822x(b)_config_init must allocate priv via probe().
    p720_09 = root / 'target/linux/generic/pending-6.18/720-09-net-phy-realtek-add-missing-probe-for-rtl822x.patch'
    txt720_09 = p720_09.read_text()
    for entry in (
        'RTL8226B_RTL8221B 2.5Gbps PHY',
        'RTL8226-CG 2.5Gbps PHY',
        'RTL8226B-CG_RTL8221B-CG 2.5Gbps PHY',
    ):
        assert entry in txt720_09, f'720-09 must cover {entry}'
    assert txt720_09.count('.probe\t\t= rtl822x_probe,') == 3, \
        '720-09 must add .probe = rtl822x_probe to all three RTL822x entries'

    # 7. Host C unit test for RTL9303 S-tag math & unroute re-insertion logic.
    run_host_c_test()
    print('ok: cr1000a ppe-xlate source invariants and host C tests passed')


def run_host_c_test() -> None:
    code = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define ETH_ALEN 6
#define VLAN_HLEN 4
#define ETH_P_8021AD 0x88a8
#define PPE_RTL9303_RX_VID_BASE 0xe00
#define PPE_RTL9303_TX_VID_BASE 0xf00

static inline uint16_t ppe_rtl9303_rx_vid(uint8_t sw, uint8_t port)
{
    return PPE_RTL9303_RX_VID_BASE | ((sw & 7) << 5) | (port & 31);
}

static inline uint16_t ppe_rtl9303_tx_vid(uint8_t sw, uint8_t port)
{
    return PPE_RTL9303_TX_VID_BASE | ((sw & 7) << 5) | (port & 31);
}

static void put_be32(uint32_t v, uint8_t *p)
{
    p[0] = (v >> 24) & 0xff;
    p[1] = (v >> 16) & 0xff;
    p[2] = (v >> 8) & 0xff;
    p[3] = v & 0xff;
}

/* Mirror ppe_rx_unroute() strip-then-reinsert sequence on a buffer with headroom. */
static size_t sim_unroute(uint8_t *buf, size_t off, size_t len, int has_eg_stag, uint16_t in_svid)
{
    uint8_t *data = buf + off;
    if (has_eg_stag) {
        memmove(data + VLAN_HLEN, data, 2 * ETH_ALEN);
        data += VLAN_HLEN;
        len -= VLAN_HLEN;
    }
    if (in_svid) {
        uint8_t *hdr = data - VLAN_HLEN;
        memmove(hdr, hdr + VLAN_HLEN, 2 * ETH_ALEN);
        put_be32(((uint32_t)ETH_P_8021AD << 16) | in_svid, hdr + 2 * ETH_ALEN);
        data = hdr;
        len += VLAN_HLEN;
    }
    memmove(buf, data, len);
    return len;
}

int main(void)
{
    /* CR1000A RTL9303 is dsa,member = <1 0>: lan1=8, lan2=20, lan3=24, moca=25 */
    assert(ppe_rtl9303_rx_vid(1, 8) == 0xe28);
    assert(ppe_rtl9303_tx_vid(1, 8) == 0xf28);
    assert(ppe_rtl9303_rx_vid(1, 20) == 0xe34);
    assert(ppe_rtl9303_tx_vid(1, 20) == 0xf34);
    assert(ppe_rtl9303_rx_vid(1, 24) == 0xe38);
    assert(ppe_rtl9303_tx_vid(1, 24) == 0xf38);
    assert(ppe_rtl9303_rx_vid(1, 25) == 0xe39);
    assert(ppe_rtl9303_tx_vid(1, 25) == 0xf39);

    /* Case 1: lan1 -> wan TCP FIN exception (no egress S-tag, must restore 0xe28) */
    uint8_t buf[64] = {0};
    size_t off = 16;
    uint8_t pkt1[14] = {1,2,3,4,5,6, 7,8,9,10,11,12, 0x08,0x00};
    memcpy(buf + off, pkt1, sizeof(pkt1));
    size_t len1 = sim_unroute(buf, off, sizeof(pkt1), 0, 0xe28);
    assert(len1 == 18);
    assert(buf[0] == 1 && buf[11] == 12);
    assert(buf[12] == 0x88 && buf[13] == 0xa8);
    assert(buf[14] == 0x0e && buf[15] == 0x28);
    assert(buf[16] == 0x08 && buf[17] == 0x00);

    /* Case 2: lan1 -> lan2 routed TCP FIN exception (egress 0xf34 stripped, 0xe28 restored) */
    memset(buf, 0, sizeof(buf));
    uint8_t pkt2[18] = {1,2,3,4,5,6, 7,8,9,10,11,12, 0x88,0xa8, 0x0f,0x34, 0x08,0x00};
    memcpy(buf + off, pkt2, sizeof(pkt2));
    size_t len2 = sim_unroute(buf, off, sizeof(pkt2), 1, 0xe28);
    assert(len2 == 18);
    assert(buf[12] == 0x88 && buf[13] == 0xa8);
    assert(buf[14] == 0x0e && buf[15] == 0x28);
    assert(buf[16] == 0x08 && buf[17] == 0x00);

    /* Case 3: wan -> lan1 TCP FIN exception (egress 0xf28 stripped, no ingress S-tag) */
    memset(buf, 0, sizeof(buf));
    uint8_t pkt3[18] = {1,2,3,4,5,6, 7,8,9,10,11,12, 0x88,0xa8, 0x0f,0x28, 0x86,0xdd};
    memcpy(buf + off, pkt3, sizeof(pkt3));
    size_t len3 = sim_unroute(buf, off, sizeof(pkt3), 1, 0);
    assert(len3 == 14);
    assert(buf[12] == 0x86 && buf[13] == 0xdd);
    puts("host-c-ok");
    return 0;
}
'''
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / 't.c'
        exe = Path(td) / 't'
        src.write_text(code)
        subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(exe)], check=True)
        out = subprocess.check_output([str(exe)], text=True).strip()
        assert out == 'host-c-ok'


def check_dtb(dtb: str, moca: bool) -> None:
    def prop(node, key, kind='u'):
        return subprocess.check_output(['fdtget', '-t', kind, dtb, node, key], text=True).strip()

    def props(node):
        return subprocess.check_output(['fdtget', '-p', dtb, node], text=True).splitlines()

    def children(node):
        return subprocess.check_output(['fdtget', '-l', dtb, node], text=True).splitlines()

    def nodes(node='/'):
        yield node
        for child in children(node):
            yield from nodes(node.rstrip('/') + '/' + child)

    names = list(nodes())

    def find(suffix):
        matches = [n for n in names if n.endswith(suffix)]
        if len(matches) != 1:
            raise ValueError(f'expected 1 node matching {suffix}, found {matches}')
        return matches[0]

    assert not any(n.endswith('/edma@3ab00000') for n in names), 'unexpected legacy edma node'
    sw = find('/ethernet-switch@3a000000')
    assert prop(sw, 'compatible', 's').startswith('qcom,ipq8074-ppe')
    assert prop(sw, 'status', 's') == 'okay'
    swp5 = find('/ethernet-switch@3a000000/ethernet-ports/ethernet-port@5')
    swp6 = find('/ethernet-switch@3a000000/ethernet-ports/ethernet-port@6')
    u1 = find('/ethernet-pcs@7a10000')
    u2 = find('/ethernet-pcs@7a20000')
    assert prop(swp5, 'phy-mode', 's') == '10gbase-r'
    assert prop(swp5, 'pcs-handle') == prop(u1, 'phandle') + ' 0'
    assert prop(swp6, 'phy-mode', 's') == 'usxgmii'
    assert prop(swp6, 'pcs-handle') == prop(u2, 'phandle') + ' 0'
    cpu = find('/switch@0/ethernet-ports/port@1b')
    assert prop(cpu, 'ethernet') == prop(swp5, 'phandle')
    pcie0 = find('/pcie@20000000')
    assert prop(pcie0, 'perst-gpios').split()[1:] == ['61', '1']
    assert prop(pcie0, 'num-lanes') == '1'
    qcn = find('/pcie@20000000/pcie@0/wifi@0,0')
    assert 'qcom,ath11k-fw-memory-mode' not in props(qcn)
    assert 'panic=10' in prop('/chosen', 'bootargs-append', 's')
    if moca:
        moca_port = find('/switch@0/ethernet-ports/port@19')
        sds7 = find('/switch@0/pcs/serdes@7')
        phy = find('/mdio@90000/ethernet-phy@f')
        assert prop(moca_port, 'reg') == '25'
        assert prop(moca_port, 'label', 's') == 'moca'
        assert 'realtek,hisgmii' in props(sds7)
        assert prop(phy, 'reset-gpios').split()[1:] == ['56', '1']
    print(f'ok: cr1000a ppe-xlate DTB verified (moca={moca})')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('source', nargs='?')
    parser.add_argument('--dtb')
    parser.add_argument('--moca', default='false')
    args = parser.parse_args()
    if args.dtb:
        check_dtb(args.dtb, args.moca == 'true')
    elif args.source:
        check_source(Path(args.source))
    else:
        parser.error('pass <source-dir> or --dtb <file>')


if __name__ == '__main__':
    main()
