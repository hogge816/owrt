#!/usr/bin/env python3
"""Exercise rtmd_map_ports() from rtl9303-mdio.c with a host-side fwnode fixture."""

from pathlib import Path
import os
import re
import shlex
import subprocess
import sys
import tempfile


DRIVER = Path('package/kernel/rtl9303/src/rtl9303-mdio.c')
FIXTURE = r'''
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;

#define RTMD_MAX_PORTS 57
#define RTMD_MAX_SMI_BUSES 4
#define PHY_MAX_ADDR 32
#define DECLARE_BITMAP(name, bits) unsigned long name[((bits) + 63) / 64]
#define ERR_PTR(err) ((void *)(intptr_t)(err))
#define IS_ERR(ptr) ((uintptr_t)(ptr) >= (uintptr_t)-4095)

struct mii_bus;
struct regmap;
struct rtmd_config {
    u16 num_buses;
    u16 num_ports;
};
struct rtmd_port {
    int page;
    bool raw;
    u8 smi_addr;
    u8 smi_bus;
};
struct rtmd_bus {
    bool is_c45;
    struct mii_bus *mii_bus;
};
struct rtmd_ctrl {
    struct regmap *map;
    const struct rtmd_config *cfg;
    struct rtmd_port port[RTMD_MAX_PORTS];
    struct rtmd_bus bus[RTMD_MAX_SMI_BUSES];
    DECLARE_BITMAP(phy_ports, RTMD_MAX_PORTS);
    DECLARE_BITMAP(sds_ports, RTMD_MAX_PORTS);
};

struct fwnode_handle {
    const char *name;
    const char *compat;
    struct fwnode_handle *parent;
    struct fwnode_handle *children[16];
    size_t child_count;
    bool has_reg;
    int reg;
    struct fwnode_handle *phy_ref;
    int refcount;
};

struct device {
    struct fwnode_handle *fwnode;
    void *drvdata;
};

static struct fwnode_handle *all_nodes[64];
static size_t all_node_count;

static void register_node(struct fwnode_handle *n)
{
    all_nodes[all_node_count++] = n;
}

static void link_child(struct fwnode_handle *parent, struct fwnode_handle *child)
{
    child->parent = parent;
    parent->children[parent->child_count++] = child;
}

static struct fwnode_handle *dev_fwnode(struct device *dev)
{
    return dev->fwnode;
}

static void *dev_get_drvdata(struct device *dev)
{
    return dev->drvdata;
}

static struct fwnode_handle *fwnode_handle_get(struct fwnode_handle *fwnode)
{
    if (fwnode && !IS_ERR(fwnode))
        fwnode->refcount++;
    return fwnode;
}

static void fwnode_handle_put(struct fwnode_handle *fwnode)
{
    if (fwnode && !IS_ERR(fwnode)) {
        if (fwnode->refcount <= 0) {
            fprintf(stderr, "double put on %s\n", fwnode->name);
            abort();
        }
        fwnode->refcount--;
    }
}

static inline void __free_fwnode_handle(struct fwnode_handle **p)
{
    if (*p && !IS_ERR(*p))
        fwnode_handle_put(*p);
}

#define __free(name) __attribute__((__cleanup__(__free_##name)))

static struct fwnode_handle *fwnode_get_parent(struct fwnode_handle *fwnode)
{
    return fwnode_handle_get(fwnode ? fwnode->parent : NULL);
}

static struct fwnode_handle *fwnode_get_named_child_node(struct fwnode_handle *fwnode,
                                                         const char *childname)
{
    if (!fwnode)
        return NULL;
    for (size_t i = 0; i < fwnode->child_count; i++) {
        if (strcmp(fwnode->children[i]->name, childname) == 0)
            return fwnode_handle_get(fwnode->children[i]);
    }
    return NULL;
}

static struct fwnode_handle *fwnode_get_next_child_node(struct fwnode_handle *parent,
                                                        struct fwnode_handle *prev)
{
    if (!parent)
        return NULL;
    size_t idx = 0;
    if (prev) {
        for (size_t i = 0; i < parent->child_count; i++) {
            if (parent->children[i] == prev) {
                idx = i + 1;
                break;
            }
        }
        fwnode_handle_put(prev);
    }
    if (idx < parent->child_count)
        return fwnode_handle_get(parent->children[idx]);
    return NULL;
}

#define fwnode_for_each_child_node_scoped(parent, child) \
    for (struct fwnode_handle *child __free(fwnode_handle) = \
             fwnode_get_next_child_node(parent, NULL); \
         child; child = fwnode_get_next_child_node(parent, child))

static bool fwnode_name_eq(struct fwnode_handle *fwnode, const char *name)
{
    return fwnode && strcmp(fwnode->name, name) == 0;
}

static int fwnode_property_read_u32(struct fwnode_handle *fwnode, const char *propname, int *val)
{
    if (!fwnode || strcmp(propname, "reg") != 0 || !fwnode->has_reg)
        return -EINVAL;
    *val = fwnode->reg;
    return 0;
}

static struct fwnode_handle *fwnode_find_reference(struct fwnode_handle *fwnode,
                                                   const char *name, unsigned int index)
{
    (void)index;
    if (!fwnode || strcmp(name, "phy-handle") != 0 || !fwnode->phy_ref)
        return ERR_PTR(-ENOENT);
    return fwnode_handle_get(fwnode->phy_ref);
}

static bool fwnode_device_is_compatible(struct fwnode_handle *fwnode, const char *compat)
{
    return fwnode && fwnode->compat && strcmp(fwnode->compat, compat) == 0;
}

static int dev_err_probe(struct device *dev, int err, const char *fmt, ...)
{
    (void)dev;
    (void)fmt;
    return err;
}

static bool test_bit(int nr, const unsigned long *addr)
{
    return (addr[nr / 64] >> (nr % 64)) & 1UL;
}

static void __set_bit(int nr, unsigned long *addr)
{
    addr[nr / 64] |= 1UL << (nr % 64);
}
'''

CASES = r'''
static int check_refcounts(const char *label)
{
    for (size_t i = 0; i < all_node_count; i++) {
        if (all_nodes[i]->refcount != 0) {
            fprintf(stderr, "%s: leaked refcount %d on node %s\n",
                    label, all_nodes[i]->refcount, all_nodes[i]->name);
            return 1;
        }
    }
    return 0;
}

static int test_cr1000a_moca(bool pkg_wrap)
{
    all_node_count = 0;
    struct fwnode_handle soc = { .name = "soc" };
    struct fwnode_handle ext_mdio = { .name = "mdio", .has_reg = true, .reg = 0x90000 };
    struct fwnode_handle ext_pkg = { .name = "ethernet-phy-package" };
    struct fwnode_handle mxl3711 = { .name = "ethernet-phy", .has_reg = true, .reg = 0x0f };

    struct fwnode_handle sw = { .name = "switch" };
    struct fwnode_handle mdio_ctrl = { .name = "mdio-controller" };
    struct fwnode_handle bus0 = { .name = "mdio-bus", .has_reg = true, .reg = 0 };
    struct fwnode_handle bus1 = { .name = "mdio-bus", .has_reg = true, .reg = 1 };
    struct fwnode_handle bus2 = { .name = "mdio-bus", .has_reg = true, .reg = 2 };
    struct fwnode_handle phy_lan2 = { .name = "ethernet-phy", .has_reg = true, .reg = 7 };
    struct fwnode_handle phy_lan3 = { .name = "ethernet-phy", .has_reg = true, .reg = 3 };
    struct fwnode_handle phy_lan1 = {
        .name = "ethernet-phy", .has_reg = true, .reg = 0,
        .compat = "ethernet-phy-ieee802.3-c45",
    };

    struct fwnode_handle ports = { .name = "ethernet-ports" };
    struct fwnode_handle port8 = { .name = "port", .has_reg = true, .reg = 8, .phy_ref = &phy_lan1 };
    struct fwnode_handle port20 = { .name = "port", .has_reg = true, .reg = 20, .phy_ref = &phy_lan2 };
    struct fwnode_handle port24 = { .name = "port", .has_reg = true, .reg = 24, .phy_ref = &phy_lan3 };
    struct fwnode_handle port25 = { .name = "port", .has_reg = true, .reg = 25, .phy_ref = &mxl3711 };
    struct fwnode_handle port27 = { .name = "port", .has_reg = true, .reg = 27 };

    struct fwnode_handle *nodes[] = {
        &soc, &ext_mdio, &ext_pkg, &mxl3711,
        &sw, &mdio_ctrl, &bus0, &bus1, &bus2, &phy_lan2, &phy_lan3, &phy_lan1,
        &ports, &port8, &port20, &port24, &port25, &port27,
    };
    for (size_t i = 0; i < sizeof(nodes) / sizeof(nodes[0]); i++)
        register_node(nodes[i]);

    link_child(&soc, &ext_mdio);
    if (pkg_wrap) {
        link_child(&ext_mdio, &ext_pkg);
        link_child(&ext_pkg, &mxl3711);
    } else {
        link_child(&ext_mdio, &mxl3711);
    }
    link_child(&sw, &mdio_ctrl);
    link_child(&mdio_ctrl, &bus0);
    link_child(&mdio_ctrl, &bus1);
    link_child(&mdio_ctrl, &bus2);
    link_child(&bus0, &phy_lan2);
    link_child(&bus1, &phy_lan3);
    link_child(&bus2, &phy_lan1);
    link_child(&sw, &ports);
    link_child(&ports, &port8);
    link_child(&ports, &port20);
    link_child(&ports, &port24);
    link_child(&ports, &port25);
    link_child(&ports, &port27);

    struct rtmd_config cfg = { .num_buses = 4, .num_ports = 28 };
    struct rtmd_ctrl ctrl = { .cfg = &cfg };
    struct device dev = { .fwnode = &mdio_ctrl, .drvdata = &ctrl };

    const char *label = pkg_wrap ? "CR1000A MoCA (packaged external PHY)" : "CR1000A MoCA (external mdio@90000)";
    int ret = rtmd_map_ports(&dev);
    if (ret != 0) {
        fprintf(stderr, "%s: expected ret=0, got %d\n", label, ret);
        return 1;
    }
    if (!test_bit(8, ctrl.phy_ports) || !test_bit(20, ctrl.phy_ports) || !test_bit(24, ctrl.phy_ports) ||
        test_bit(25, ctrl.phy_ports) || test_bit(27, ctrl.phy_ports) ||
        test_bit(25, ctrl.sds_ports) || !test_bit(27, ctrl.sds_ports) ||
        !ctrl.bus[2].is_c45 || ctrl.bus[0].is_c45 ||
        ctrl.port[8].smi_bus != 2 || ctrl.port[8].smi_addr != 0 ||
        ctrl.port[20].smi_bus != 0 || ctrl.port[20].smi_addr != 7 ||
        ctrl.port[24].smi_bus != 1 || ctrl.port[24].smi_addr != 3) {
        fprintf(stderr, "%s: unexpected port/bus bitmap mapping\n", label);
        return 1;
    }
    if (check_refcounts(label))
        return 1;
    printf("ok: %s\n", label);
    return 0;
}

static int test_illegal_own_bus(void)
{
    all_node_count = 0;
    struct fwnode_handle sw = { .name = "switch" };
    struct fwnode_handle mdio_ctrl = { .name = "mdio-controller" };
    struct fwnode_handle bad_bus = { .name = "mdio-bus", .has_reg = true, .reg = 4 };
    struct fwnode_handle phy = { .name = "ethernet-phy", .has_reg = true, .reg = 1 };
    struct fwnode_handle ports = { .name = "ethernet-ports" };
    struct fwnode_handle port8 = { .name = "port", .has_reg = true, .reg = 8, .phy_ref = &phy };
    struct fwnode_handle *nodes[] = { &sw, &mdio_ctrl, &bad_bus, &phy, &ports, &port8 };
    for (size_t i = 0; i < sizeof(nodes) / sizeof(nodes[0]); i++)
        register_node(nodes[i]);
    link_child(&sw, &mdio_ctrl);
    link_child(&mdio_ctrl, &bad_bus);
    link_child(&bad_bus, &phy);
    link_child(&sw, &ports);
    link_child(&ports, &port8);

    struct rtmd_config cfg = { .num_buses = 4, .num_ports = 28 };
    struct rtmd_ctrl ctrl = { .cfg = &cfg };
    struct device dev = { .fwnode = &mdio_ctrl, .drvdata = &ctrl };

    int ret = rtmd_map_ports(&dev);
    if (ret != -EINVAL) {
        fprintf(stderr, "illegal own bus: expected -EINVAL, got %d\n", ret);
        return 1;
    }
    if (check_refcounts("illegal own bus"))
        return 1;
    printf("ok: illegal own bus rejected\n");
    return 0;
}

static int test_illegal_and_duplicate_ports(void)
{
    all_node_count = 0;
    struct fwnode_handle sw = { .name = "switch" };
    struct fwnode_handle mdio_ctrl = { .name = "mdio-controller" };
    struct fwnode_handle ports = { .name = "ethernet-ports" };
    struct fwnode_handle bad_port = { .name = "port", .has_reg = true, .reg = 29 };
    struct fwnode_handle *nodes[] = { &sw, &mdio_ctrl, &ports, &bad_port };
    for (size_t i = 0; i < sizeof(nodes) / sizeof(nodes[0]); i++)
        register_node(nodes[i]);
    link_child(&sw, &mdio_ctrl);
    link_child(&sw, &ports);
    link_child(&ports, &bad_port);

    struct rtmd_config cfg = { .num_buses = 4, .num_ports = 28 };
    struct rtmd_ctrl ctrl = { .cfg = &cfg };
    struct device dev = { .fwnode = &mdio_ctrl, .drvdata = &ctrl };

    int ret = rtmd_map_ports(&dev);
    if (ret != -EINVAL || check_refcounts("illegal port number"))
        return 1;

    all_node_count = 0;
    struct fwnode_handle sw2 = { .name = "switch" };
    struct fwnode_handle mdio_ctrl2 = { .name = "mdio-controller" };
    struct fwnode_handle ports2 = { .name = "ethernet-ports" };
    struct fwnode_handle p1 = { .name = "port", .has_reg = true, .reg = 27 };
    struct fwnode_handle p2 = { .name = "port", .has_reg = true, .reg = 27 };
    struct fwnode_handle *nodes2[] = { &sw2, &mdio_ctrl2, &ports2, &p1, &p2 };
    for (size_t i = 0; i < sizeof(nodes2) / sizeof(nodes2[0]); i++)
        register_node(nodes2[i]);
    link_child(&sw2, &mdio_ctrl2);
    link_child(&sw2, &ports2);
    link_child(&ports2, &p1);
    link_child(&ports2, &p2);

    memset(&ctrl, 0, sizeof(ctrl));
    ctrl.cfg = &cfg;
    dev.fwnode = &mdio_ctrl2;
    ret = rtmd_map_ports(&dev);
    if (ret != -EINVAL || check_refcounts("duplicate port number"))
        return 1;

    printf("ok: illegal and duplicate port numbers rejected\n");
    return 0;
}

int main(void)
{
    int fail = 0;
    fail |= test_cr1000a_moca(false);
    fail |= test_cr1000a_moca(true);
    fail |= test_illegal_own_bus();
    fail |= test_illegal_and_duplicate_ports();
    return fail != 0;
}
'''


def main(arg):
    source = Path(arg)
    if source.is_dir():
        source /= DRIVER
    text = source.read_text()
    get_bus = re.search(
        r'^static struct fwnode_handle \*rtmd_get_bus_node\([^\n]+\n.*?^}',
        text, re.MULTILINE | re.DOTALL,
    )
    map_ports = re.search(
        r'^static int rtmd_map_ports\([^\n]+\n.*?^}',
        text, re.MULTILINE | re.DOTALL,
    )
    if not get_bus or not map_ports:
        raise SystemExit(f'rtmd_get_bus_node/rtmd_map_ports not found in {source}')
    with tempfile.TemporaryDirectory(prefix='cr1000a-rtl9303-mdio-') as directory:
        driver = Path(directory) / 'test.c'
        binary = driver.with_suffix('')
        driver.write_text(FIXTURE + get_bus.group() + '\n\n' + map_ports.group() + '\n' + CASES)
        compiler = shlex.split(os.environ.get('CC', 'cc'))
        subprocess.run([*compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        str(driver), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} OPENWRT_SOURCE_DIR_OR_DRIVER_FILE')
    main(sys.argv[1])
