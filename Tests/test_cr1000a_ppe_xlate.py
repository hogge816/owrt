#!/usr/bin/env python3
"""Static, DTB, and host C unit tests for the CR1000A ppe-xlate (PR #28166) port."""

import argparse
from pathlib import Path
import re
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

    # 7. RTL9303 shared bridge-domain TX VID (phase 1 of the Wi-Fi<->LAN offload design).
    tag_h = root / 'target/linux/qualcommax/patches-6.18/0992-net-dsa-rtl9303-track-port-forwarding-offload.patch'
    assert 'u16 bridge_vid;' in tag_h.read_text(), 'tag_data must publish bridge_vid to PPE'
    check_rtl9303_bridge_vid((root / 'package/kernel/rtl9303/src/rtl9303-dsa.c').read_text())

    # 8. XGMAC giant-packet limit: LEN_CHECK (GPSLCE) without a GPSL value
    #    caps RX at the 1518-byte default, dropping S-tagged full-size frames
    #    from the RTL9303 CPU link (lan-cpu is an XGMAC port).
    ppe = root / 'target/linux/qualcommax/files/drivers/net/ethernet/qualcomm/ppe_v1'
    assert re.search(r'#define PPE_XGMAC_GPSL\s+GENMASK\(29, 16\)', (ppe / 'ppe_regs.h').read_text()), \
        'GPSL field must be bits 29:16 of XGMAC RX_CONF'
    xgmac_init = _c_function((ppe / 'ppe_port.c').read_text(), 'ppe_xgmac_init')
    assert 'FIELD_PREP(PPE_XGMAC_GPSL, PPE_MAX_FRAME)' in xgmac_init, \
        'ppe_xgmac_init must raise GPSL to PPE_MAX_FRAME like the GMAC path'

    # 9. PPE aggregation of the cascaded RTL9303 (design section 3.3).
    l2 = (ppe / 'ppe_l2.c').read_text()
    assert 'READ_ONCE(data->bridge_vid)' in l2, \
        'aggregation must read the published bridge VID'
    assert '.s_fmt = PPE_FMT_UNTAGGED' in l2 and \
        '.s_vid_cmd = PPE_XLT_VID_SET' in l2, \
        'EG_XLT must SET the shared TX VID on untagged frames only'
    for mask in ('e.uuc &= ~BIT(b->agg_port)', 'e.umc &= ~BIT(b->agg_port)',
                 'e.bc &= ~BIT(b->agg_port)'):
        assert mask in l2, f'flood masks must exclude the conduit: {mask}'
    assert '.vsi = ppe_dsa_vsi(d)' in l2, \
        'aggregated ports and their routed flows use the bridge domain'
    lane = (ppe / 'ppe_lane.c').read_text()
    assert '0xe00' in lane and 'EDMA_PH_STAG' in lane, \
        'lane must accept only the per-port RX S-tag when bridged'
    rx = (ppe / 'ppe_edma_rx.c').read_text()
    assert 'ETH_P_8021AD' in rx and 'memmove(data + VLAN_HLEN, data' in rx, \
        'ppe_rx_lane must strip the RX S-tag before the interface'

    # 10. Host C unit test for RTL9303 S-tag math & unroute re-insertion logic.
    run_host_c_test()
    print('ok: cr1000a ppe-xlate source invariants and host C tests passed')


def _c_function(src: str, name: str) -> str:
    match = re.search(rf'^static [^\n]*\b{name}\(.*?^}}', src, re.M | re.S)
    assert match, f'missing {name}'
    return match[0]


def check_rtl9303_bridge_vid(src: str) -> None:
    """The shared TX VID must never weaken per-port RX identity or bypass isolation."""
    assert '#define RTL9303_BR_VID_BASE\t0xd00' in src
    # Never part of the RX VID space (0xe..) or of the CPU ingress conversion table.
    ivc = _c_function(src, 'rtl9303_ivc_setup')
    assert 'bridge_vid' not in ivc and 'BR_VID' not in ivc, 'bridge VID must bypass the CPU IVC'
    assert 'rtl9303_bridge_vid' in _c_function(src, 'rtl9303_vlan_reset'), \
        'bridge VIDs must be reserved against customer VLANs'
    assert 'rtl9303_bridge_vid' not in _c_function(src, 'rtl9303_get_symmetric_vlan')
    assert 'priv->bridge_vid' in _c_function(src, 'rtl9303_teardown'), 'teardown must clear the row'
    apply_body = _c_function(src, 'rtl9303_apply_bridge')
    assert 'rtl9303_bridge_tx_vid(priv, svl)' in apply_body
    flat = re.sub(r'\s+', ' ', apply_body)
    assert 'svl | BIT(priv->cpu_port), svl, true, RTL9303_PROFILE' in flat, \
        'bridge VID: members=domain+CPU, user ports untagged, shared FID, RX profile'
    assert 'WRITE_ONCE(priv->tag_data.bridge_vid, br_vid)' in apply_body, \
        'bridge VID must be published only after the VLAN row is written'
    assert 'WRITE_ONCE(priv->tag_data.bridge_vid, 0)' in apply_body, \
        'bridge VID must be unpublished before reconfiguration'
    for fn in ('rtl9303_stop', 'rtl9303_teardown'):
        assert 'WRITE_ONCE(priv->tag_data.bridge_vid, 0)' in _c_function(src, fn), \
            f'{fn} must withdraw the published bridge VID'

    code = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define BIT(n) (1UL << (n))
#define __ffs(x) ((unsigned long)__builtin_ctzl(x))
#define RTL9303_PORTS 28
#define RTL9303_BR_VID_BASE 0xd00
#define BR_STATE_FORWARDING 3
#define BR_STATE_BLOCKING 4
#define BR_LEARNING BIT(5)
#define BR_FLOOD BIT(6)
#define BR_BCAST_FLOOD BIT(7)
#define BR_ISOLATED BIT(16)

struct dsa_switch { unsigned int index; };
struct rtl9303_port { u8 bridge; u8 stp; bool filtering; unsigned long flags; };
struct rtl9303 { struct dsa_switch ds; struct rtl9303_port ports[RTL9303_PORTS]; };

''' + _c_function(src, 'rtl9303_bridge_vid') + '\n\n' + _c_function(src, 'rtl9303_bridge_tx_vid') + r'''

static void setup(struct rtl9303 *p)
{
    int port;

    *p = (struct rtl9303){ .ds = { .index = 1 } };
    /* CR1000A: lan1=8, lan2=20, lan3=24, moca=25, all in Linux bridge 1 */
    for (port = 0; port < RTL9303_PORTS; port++)
        p->ports[port] = (struct rtl9303_port){ .stp = BR_STATE_FORWARDING,
                                                .flags = BR_LEARNING | BR_FLOOD | BR_BCAST_FLOOD };
    p->ports[8].bridge = p->ports[20].bridge = p->ports[24].bridge = p->ports[25].bridge = 1;
}

int main(void)
{
    struct rtl9303 p;
    const u32 svl = BIT(8) | BIT(20) | BIT(24) | BIT(25);

    setup(&p);
    assert(rtl9303_bridge_tx_vid(&p, 0) == 0);
    /* switch 1, bridge 1: must be neither an RX (0xe..) nor a directed TX (0xf..) VID */
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0xd21);
    assert((rtl9303_bridge_tx_vid(&p, svl) & 0xf00) == 0xd00);
    p.ports[8].bridge = p.ports[20].bridge = p.ports[24].bridge = p.ports[25].bridge = 3;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0xd23);
    setup(&p);

    /* Each condition that makes hardware forwarding differ from the bridge's policy. */
    p.ports[24].stp = BR_STATE_BLOCKING;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0);
    setup(&p);
    p.ports[20].flags |= BR_ISOLATED;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0);
    setup(&p);
    p.ports[25].flags &= ~BR_LEARNING;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0);
    setup(&p);
    p.ports[8].filtering = true;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0);
    setup(&p);
    /* Ports outside the shared domain do not matter... */
    p.ports[3].stp = BR_STATE_BLOCKING;
    p.ports[3].flags |= BR_ISOLATED;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0xd21);
    /* ...unless they belong to a second bridge (conservative fallback). */
    p.ports[3].bridge = 2;
    assert(rtl9303_bridge_tx_vid(&p, svl) == 0);
    puts("bridge-vid-ok");
    return 0;
}
'''
    with tempfile.TemporaryDirectory() as td:
        source = Path(td) / 'b.c'
        exe = Path(td) / 'b'
        source.write_text(code)
        subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(exe)], check=True)
        assert subprocess.check_output([str(exe)], text=True).strip() == 'bridge-vid-ok'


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
    parser.add_argument('--rtl9303-src', help='only check a patched rtl9303-dsa.c')
    parser.add_argument('--moca', default='false')
    args = parser.parse_args()
    if args.rtl9303_src:
        check_rtl9303_bridge_vid(Path(args.rtl9303_src).read_text())
        print('ok: rtl9303 bridge TX VID invariants')
    elif args.dtb:
        check_dtb(args.dtb, args.moca == 'true')
    elif args.source:
        check_source(Path(args.source))
    else:
        parser.error('pass <source-dir> or --dtb <file>')


if __name__ == '__main__':
    main()
