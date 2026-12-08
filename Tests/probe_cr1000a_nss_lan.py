#!/usr/bin/env python3
"""Probe whether the pinned NSS VLAN encoder can express RTL9303's two VIDs."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def probe(root):
    flow = (root / 'package/qca-nss/nss-wifi-drv/src/nss_flow.c').read_text()
    tag = (root / 'target/linux/generic/hack-6.18/753-net-dsa-add-rtl9303-8021ad-tag-driver.patch').read_text()
    body = re.search(r'^static void nss_flow_encap_get\(.*?^}', flow, re.M | re.S)
    if not body:
        raise RuntimeError('NSS VLAN encoder not found')
    values = {}
    for text, key in [(tag, 'RTL9303_VID_BASE'), (tag, 'RTL9303_TX_VID_BASE'),
                      (flow, 'NSS_FLOW_VLAN_NONE')]:
        value = re.search(rf'#define {key}\s+(0x[0-9a-f]+)', text)
        if not value:
            raise RuntimeError(f'missing {key}')
        values[key] = value[1]
    c = '''#include <stdint.h>
#include <stdio.h>
#include <assert.h>
typedef uint32_t u32;
#define FLOW_OFFLOAD_DIR_MAX 2
struct nss_flow_dir { unsigned vtpid, vid; };
struct pppoe { int if_num; };
struct nss_flow_entry { struct nss_flow_dir dir[2]; struct pppoe *pppoe; int pppoe_dir; };
struct nss_flow_encap { u32 vlan[2]; int pppoe[2]; };
'''
    c += ''.join(f'#define {key} {value}\n' for key, value in values.items())
    c += body[0] + '''
int main(void)
{
    const unsigned port = (1 << 5) | 24;
    const u32 from_lan = (0x88a8U << 16) | (RTL9303_VID_BASE | port);
    const u32 to_lan = (0x88a8U << 16) | (RTL9303_TX_VID_BASE | port);
    struct nss_flow_entry e = {0};
    struct nss_flow_encap enc = {0};
    e.dir[1].vtpid = 0x88a8;
    e.dir[1].vid = to_lan & 0xfff;
    nss_flow_encap_get(&e, &enc);
    assert(enc.vlan[0] == to_lan && enc.vlan[1] == NSS_FLOW_VLAN_NONE);
    assert(enc.vlan[0] != from_lan);
    e.dir[1].vid = from_lan & 0xfff;
    nss_flow_encap_get(&e, &enc);
    assert(enc.vlan[0] == from_lan && enc.vlan[0] != to_lan);
    printf("RTL9303 switch 1 port 24: RX VID %#x, TX VID %#x; pinned encoder has one LAN-side tag for both directions\\n",
           from_lan & 0xfff, to_lan & 0xfff);
    return 0;
}
'''
    with tempfile.TemporaryDirectory(prefix='cr1000a-nss-lan-') as path:
        source, app = Path(path) / 'probe.c', Path(path) / 'probe'
        source.write_text(c)
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(app)], check=True)
        subprocess.run([str(app)], check=True)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} PINNED_OPENWRT_DIR')
    probe(Path(sys.argv[1]))
