#!/usr/bin/env python3
"""Exercise the actual PPE port resolver with a host-side netdev/DSA fixture."""

from pathlib import Path
import re
import shlex
import os
import subprocess
import sys
import tempfile


DRIVER = Path('target/linux/qualcommax/files/drivers/net/ethernet/qualcomm/qca_ppe_flow_offload.c')
FIXTURE = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <stdlib.h>
typedef uint16_t u16;
typedef uint8_t u8;
struct dsa_port;
struct net_device {
    int ifindex;
    u8 dev_addr[6];
    struct dsa_port *port;
    struct net_device *master;
    bool bridge;
};
struct dsa_switch { int index; struct dsa_port *users[3]; };
struct tag_ops { int proto; };
struct dsa_port {
    int index;
    struct net_device *user, *conduit;
    struct dsa_port *cpu_dp;
    struct dsa_switch *ds;
    struct tag_ops *tag_ops;
};
struct qca_ppe_priv { struct dsa_switch ds; };
static int init_net, rcu_depth;
static struct net_device *net_devices[32];
#define DSA_TAG_PROTO_RTL9303_8021AD 35
#define QCA_PPE_DSA_TX_VID_BASE 0xf00
#define QCA_PPE_DSA_RX_VID_BASE 0xe00
#define IS_ERR(p) ((p) == NULL)
#define dsa_switch_for_each_user_port(dp, sw) \
    for (unsigned int i = 0; ((dp) = (sw)->users[i]) != NULL; i++)
static void ether_addr_copy(u8 *to, const u8 *from) { memcpy(to, from, 6); }
static void eth_zero_addr(u8 *addr) { memset(addr, 0, 6); }
static void rcu_read_lock(void) { rcu_depth++; }
static void rcu_read_unlock(void) { rcu_depth--; }
static struct net_device *__dev_get_by_index(int *net, int ifindex)
{
    if (net != &init_net || !rcu_depth)
        abort();
    return net_devices[ifindex];
}
static bool dsa_user_dev_check(struct net_device *dev) { return dev->port != NULL; }
static struct dsa_port *dsa_port_from_netdev(struct net_device *dev) { return dev->port; }
static struct net_device *dsa_port_to_conduit(struct dsa_port *dp) { return dp->conduit; }
static inline struct net_device *netdev_master_upper_dev_get_rcu(struct net_device *dev)
{
    if (!rcu_depth)
        abort();
    return dev->master;
}
static inline bool netif_is_bridge_master(const struct net_device *dev) { return dev->bridge; }
static inline int *dev_net(const struct net_device *dev) { (void)dev; return &init_net; }
static inline bool net_eq(const int *a, const int *b) { return a == b; }
'''
CASES = r'''
static const u8 zero_mac[6];
static int failures;

static void check(struct qca_ppe_priv *priv, const char *label, int ifindex,
                  bool egress, bool want_mac, int port, u16 vid, const u8 *mac)
{
    u16 found_vid = 42;
    u8 found_mac[6] = { 1, 2, 3, 4, 5, 6 };
    int found_port = ppe_flow_port_by_ifindex(priv, ifindex, &found_vid,
                                              want_mac ? found_mac : NULL, egress);
    if (found_port != port || found_vid != vid || rcu_depth ||
        (want_mac && memcmp(found_mac, mac, sizeof(found_mac)))) {
        fprintf(stderr, "%s: expected port=%d vid=%04x MAC suffix=%02x, "
                "got port=%d vid=%04x MAC suffix=%02x\n",
                label, port, vid, mac[5], found_port, found_vid, found_mac[5]);
        failures++;
    } else {
        printf("ok: %s\n", label);
    }
}

int main(void)
{
    struct net_device lan = { .ifindex = 8, .dev_addr = {2, 0, 0, 0, 0, 8} };
    struct net_device bridge = { .ifindex = 9, .dev_addr = {2, 0, 0, 0, 0, 9}, .bridge = true };
    struct net_device other = { .ifindex = 10, .dev_addr = {2, 0, 0, 0, 0, 10} };
    struct net_device conduit = { .ifindex = 5 };
    struct net_device wan = { .ifindex = 6 };
    struct dsa_port conduit_port = { .index = 5, .user = &conduit };
    struct dsa_port wan_port = { .index = 6, .user = &wan };
    struct tag_ops tags = { .proto = DSA_TAG_PROTO_RTL9303_8021AD };
    struct dsa_switch external = { .index = 2 };
    struct dsa_port cpu = { .tag_ops = &tags };
    struct dsa_port lan_port = {
        .index = 24, .user = &lan, .conduit = &conduit, .cpu_dp = &cpu, .ds = &external
    };
    struct qca_ppe_priv priv = { .ds.users = { &conduit_port, &wan_port } };
    const u16 rx_vid = QCA_PPE_DSA_RX_VID_BASE | (external.index << 5) | lan_port.index;
    const u16 tx_vid = QCA_PPE_DSA_TX_VID_BASE | (external.index << 5) | lan_port.index;

    lan.port = &lan_port;
    net_devices[lan.ifindex] = &lan;
    lan.master = &bridge;
    check(&priv, "custom bridge MAC", lan.ifindex, false, true, 5, rx_vid, bridge.dev_addr);
    check(&priv, "cascade egress mapping", lan.ifindex, true, false, 5, tx_vid, zero_mac);
    lan.master = NULL;
    check(&priv, "standalone port", lan.ifindex, false, true, 5, rx_vid, lan.dev_addr);
    lan.master = &other;
    check(&priv, "non-bridge master", lan.ifindex, false, true, 5, rx_vid, lan.dev_addr);
    check(&priv, "direct PPE port", wan.ifindex, false, true, 6, 0, zero_mac);
    tags.proto = 0;
    check(&priv, "unsupported tagger", lan.ifindex, false, true, -EOPNOTSUPP, 0, zero_mac);
    return failures != 0;
}
'''


def main(arg):
    source = Path(arg)
    if source.is_dir():
        source /= DRIVER
    text = source.read_text()
    resolver = re.search(r'^static int ppe_flow_port_by_ifindex\([^\n]+\n.*?^}',
                         text, re.MULTILINE | re.DOTALL)
    if not resolver:
        raise SystemExit(f'PPE port resolver not found in {source}')
    with tempfile.TemporaryDirectory(prefix='cr1000a-ppe-') as directory:
        driver = Path(directory) / 'test.c'
        binary = driver.with_suffix('')
        driver.write_text(FIXTURE + resolver.group() + '\n' + CASES)
        compiler = shlex.split(os.environ.get('CC', 'cc'))
        subprocess.run([*compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        str(driver), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} OPENWRT_SOURCE_DIR_OR_DRIVER_FILE')
    main(sys.argv[1])
