#!/usr/bin/env python3
"""Exercise RTL9303 SVL FID programming, multi-bridge guards, and FDB deletion."""

from pathlib import Path
import os
import re
import shlex
import subprocess
import sys
import tempfile


DRIVER = Path('package/kernel/rtl9303/src/rtl9303-dsa.c')
MACROS = (
    'RTL9303_PORTS',
    'RTL9303_VID_BASE',
    'RTL9303_TX_VID_BASE',
    'RTL9303_PROFILE',
    'RTL9303_TX_PROFILE',
    'RTL9303_FID_BASE',
    'RTL9303_BRIDGES',
    'RTL9303_VLAN_CTRL',
    'RTL9303_VLAN_UC_SVL_FID',
    'RTL9303_MAC_RX_TX',
)
FUNCTIONS = (
    'rtl9303_svl_bridge',
    'rtl9303_apply_bridge',
    'rtl9303_bridge_join',
    'rtl9303_vlan_filtering',
    'rtl9303_fdb_key',
    'rtl9303_fdb_update',
)

FIXTURE = r'''
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;

#define ETH_ALEN 6
#define VLAN_N_VID 4096
#define VLAN_VID_MASK 0x0fff
#define ETH_P_8021Q 0x8100
#define ETH_P_8021AD 0x88a8
#define BIT(n) (1U << (n))
#define GENMASK(h, l) (((~0U) - (1U << (l)) + 1) & (~0U >> (31 - (h))))
#define FIELD_PREP(mask, val) (((u32)(val) << __builtin_ctz(mask)) & (mask))
#define WRITE_ONCE(x, val) ((x) = (val))
#define RTL9303_MAC_CTRL(p) (0x3268 + (p) * 64)
#define BR_STATE_LEARNING 2
#define BR_STATE_FORWARDING 3
#define BR_LEARNING (1UL << 0)
#define BR_FLOOD (1UL << 1)
#define BR_BCAST_FLOOD (1UL << 2)
#define BR_MCAST_FLOOD (1UL << 3)
#define BR_ISOLATED (1UL << 4)
#define BR_HAIRPIN_MODE (1UL << 5)
#define BR_PORT_LOCKED (1UL << 6)
#define DSA_DB_PORT 1
#define DSA_DB_BRIDGE 2
#define __ffs(x) (__builtin_ctz(x))
#define lockdep_assert_held(m) ((void)(m))
#define NL_SET_ERR_MSG_MOD(extack, msg) ((void)(extack), (void)(msg))

struct list_head {
    struct list_head *next, *prev;
};

#define LIST_HEAD_INIT(name) { &(name), &(name) }
#define container_of(ptr, type, member) \
    ((type *)((char *)(ptr) - offsetof(type, member)))
#define list_entry(ptr, type, member) container_of(ptr, type, member)
#define list_for_each_entry(pos, head, member) \
    for (pos = list_entry((head)->next, typeof(*pos), member); \
         &pos->member != (head); \
         pos = list_entry(pos->member.next, typeof(*pos), member))

static inline void INIT_LIST_HEAD(struct list_head *list)
{
    list->next = list;
    list->prev = list;
}

static inline void list_add_tail(struct list_head *new, struct list_head *head)
{
    struct list_head *prev = head->prev;
    prev->next = new;
    new->prev = prev;
    new->next = head;
    head->prev = new;
}

static inline void list_del(struct list_head *entry)
{
    entry->next->prev = entry->prev;
    entry->prev->next = entry->next;
    entry->next = NULL;
    entry->prev = NULL;
}

struct mutex { int locked; };
static int mutex_lock_depth;
static inline void mutex_lock(struct mutex *m) { m->locked++; mutex_lock_depth++; }
static inline void mutex_unlock(struct mutex *m) { m->locked--; mutex_lock_depth--; }
static inline void __guard_mutex_cleanup(struct mutex **mp) { if (*mp) mutex_unlock(*mp); }
#define guard(name) __attribute__((__cleanup__(__guard_mutex_cleanup))) struct mutex *_g = _guard_take
static inline struct mutex *_guard_take(struct mutex *m) { mutex_lock(m); return m; }

static inline bool ether_addr_equal(const u8 *a, const u8 *b)
{
    return memcmp(a, b, ETH_ALEN) == 0;
}

static inline void ether_addr_copy(u8 *dst, const u8 *src)
{
    memcpy(dst, src, ETH_ALEN);
}

static inline void *kzalloc_obj_impl(size_t sz) { return calloc(1, sz); }
#define kzalloc_obj(x) kzalloc_obj_impl(sizeof(x))
#define kfree(p) free(p)

struct regmap {
    u32 vlan_ctrl;
    u32 last_reg;
    u32 last_mask;
    u32 last_val;
    int vlan_ctrl_writes;
    int fail_vlan_ctrl;
};

static int regmap_update_bits(struct regmap *map, unsigned int reg,
                              unsigned int mask, unsigned int val)
{
    if (reg == 0x82d4) {
        if (map->fail_vlan_ctrl)
            return -EIO;
        map->last_reg = reg;
        map->last_mask = mask;
        map->last_val = val;
        map->vlan_ctrl = (map->vlan_ctrl & ~mask) | (val & mask);
        map->vlan_ctrl_writes++;
    }
    return 0;
}

struct net_device {
    bool vlan_enabled;
    u16 vlan_proto;
    unsigned long br_flags;
    u8 stp_state;
};

struct netlink_ext_ack { int dummy; };
struct dsa_bridge { u8 num; struct net_device *dev; };
struct dsa_db { int type; struct dsa_bridge bridge; };
struct dsa_port { struct net_device *user; };
struct dsa_switch { int index; void *priv; struct dsa_port ports[32]; };
struct rtl9303_tag_data { u32 fwd_mask; };
struct rtl9303_port {
    u8 bridge;
    u8 stp;
    bool filtering;
    u16 vlan_proto;
    unsigned long flags;
};
struct rtl9303_vlan {
    u32 members;
    u32 untagged;
};
struct rtl9303_fdb_entry {
    struct list_head list;
    u8 addr[ETH_ALEN];
    u16 vid;
    u16 key;
    u8 port;
    u8 bridge;
};
struct rtl9303 {
    struct dsa_switch ds;
    struct regmap *map;
    struct mutex table_lock;
    struct rtl9303_port ports[28];
    struct rtl9303_vlan vlans[VLAN_N_VID];
    struct rtl9303_tag_data tag_data;
    struct list_head fdb;
    bool bridge_valid;
    u32 enabled;
    u32 user_mask;
    u32 vlan_offload;
    int cpu_port;
};

static struct dsa_port *dsa_to_port(struct dsa_switch *ds, int port) { return &ds->ports[port]; }
static bool br_port_flag_is_set(const struct net_device *dev, unsigned long flag) { return (dev->br_flags & flag) != 0; }
static bool br_vlan_enabled(const struct net_device *dev) { return dev->vlan_enabled; }
static int br_vlan_get_proto(const struct net_device *dev, u16 *proto) { *proto = dev->vlan_proto; return 0; }
static u8 br_port_get_stp_state(const struct net_device *dev) { return dev->stp_state; }

static int fdb_write_calls;
static int fdb_del_calls;
static u16 last_fdb_del_key;
static int last_fdb_del_port;
static u8 last_fdb_del_addr[ETH_ALEN];
static u32 vlan_write_fids[32];

static u16 rtl9303_vid(struct dsa_switch *ds, int port)
{
    return 0xe00 | (ds->index << 5) | port;
}

static u32 rtl9303_vlan_offload_mask(struct rtl9303 *priv)
{
    u32 mask = 0;
    for (int p = 0; p < 28; p++) {
        if (priv->ports[p].bridge && priv->ports[p].filtering)
            mask |= BIT(p);
    }
    return mask;
}

static int rtl9303_vlan_sync(struct rtl9303 *priv, u32 vlan_offload) { (void)priv; (void)vlan_offload; return 0; }
static int rtl9303_fdb_sync(struct rtl9303 *priv, u32 vlan_offload) { (void)priv; (void)vlan_offload; return 0; }
static int rtl9303_vlan_port(struct rtl9303 *priv, int p, bool native) { (void)priv; (void)p; (void)native; return 0; }
static int rtl9303_vlan_write(struct rtl9303 *priv, u16 vid, u32 members,
                              u32 untagged, int fid, bool shared, int profile)
{
    (void)priv; (void)members; (void)untagged; (void)shared; (void)profile;
    vlan_write_fids[vid & 31] = (u32)fid;
    return 0;
}
static int rtl9303_isolate(struct rtl9303 *priv, int p, u32 forward) { (void)priv; (void)p; (void)forward; return 0; }
static int rtl9303_flush_port(struct rtl9303 *priv, int p) { (void)priv; (void)p; return 0; }
static int rtl9303_learning(struct rtl9303 *priv, int p, bool enable) { (void)priv; (void)p; (void)enable; return 0; }
static void rtl9303_stop(struct rtl9303 *priv) { priv->bridge_valid = false; }
static int rtl9303_apply_bridge(struct rtl9303 *priv);
static void rtl9303_rollback(struct rtl9303 *priv) { (void)rtl9303_apply_bridge(priv); }

static int rtl9303_fdb_write(struct rtl9303 *priv, int port, const u8 *addr,
                             u16 key, u16 vid, bool add)
{
    (void)priv; (void)vid;
    fdb_write_calls++;
    if (!add) {
        fdb_del_calls++;
        last_fdb_del_key = key;
        last_fdb_del_port = port;
        ether_addr_copy(last_fdb_del_addr, addr);
    }
    return 0;
}
'''

CASES = r'''
static int failures;

static void check(bool cond, const char *label)
{
    if (!cond) {
        fprintf(stderr, "FAIL: %s\n", label);
        failures++;
    } else {
        printf("ok: %s\n", label);
    }
}

static void init_priv(struct rtl9303 *priv, struct regmap *map)
{
    memset(priv, 0, sizeof(*priv));
    memset(map, 0, sizeof(*map));
    map->vlan_ctrl = 0x00000020; /* live router reset value observed on CR1000A */
    priv->ds.index = 0;
    priv->ds.priv = priv;
    priv->map = map;
    priv->cpu_port = 27;
    priv->user_mask = BIT(8) | BIT(20) | BIT(24);
    priv->enabled = priv->user_mask;
    INIT_LIST_HEAD(&priv->fdb);
    fdb_write_calls = 0;
    fdb_del_calls = 0;
    last_fdb_del_key = 0;
    last_fdb_del_port = -1;
    memset(last_fdb_del_addr, 0, sizeof(last_fdb_del_addr));
    memset(vlan_write_fids, 0, sizeof(vlan_write_fids));
}

int main(void)
{
    struct rtl9303 priv;
    struct regmap map;
    struct net_device br1_unaware = { .vlan_enabled = false, .vlan_proto = ETH_P_8021Q };
    struct net_device br1_aware = { .vlan_enabled = true, .vlan_proto = ETH_P_8021Q };
    struct net_device br2_unaware = { .vlan_enabled = false, .vlan_proto = ETH_P_8021Q };
    struct net_device dev8 = { .br_flags = BR_FLOOD | BR_BCAST_FLOOD | BR_LEARNING, .stp_state = BR_STATE_FORWARDING };
    struct net_device dev20 = { .br_flags = BR_FLOOD | BR_BCAST_FLOOD | BR_LEARNING, .stp_state = BR_STATE_FORWARDING };
    struct net_device dev24 = { .br_flags = BR_FLOOD | BR_BCAST_FLOOD | BR_LEARNING, .stp_state = BR_STATE_FORWARDING };
    struct dsa_bridge b1_unaware = { .num = 1, .dev = &br1_unaware };
    struct dsa_bridge b1_aware = { .num = 1, .dev = &br1_aware };
    struct dsa_bridge b2_unaware = { .num = 2, .dev = &br2_unaware };
    struct rtl9303_fdb_entry fdb_probe = { .port = 27, .vid = 0, .bridge = 1 };
    bool tx_fwd = true;
    u16 hw_vid = 0;
    int ret;

    /* Case 1: Single VLAN-unaware bridge programs UC_SVL_FID = 49 (0x0c40), preserves other bits */
    init_priv(&priv, &map);
    priv.ds.ports[8].user = &dev8;
    ret = rtl9303_bridge_join(&priv.ds, 8, b1_unaware, &tx_fwd, NULL);
    check(ret == 0 && !tx_fwd, "single unaware bridge join succeeds");
    check(map.last_reg == RTL9303_VLAN_CTRL &&
          map.last_mask == GENMASK(17, 6) &&
          map.last_val == (49U << 6) &&
          map.vlan_ctrl == (0x20U | (49U << 6)),
          "single unaware bridge programs 0x82d4 UC_SVL_FID=49");
    check(rtl9303_fdb_key(&priv, &fdb_probe, priv.vlan_offload, &hw_vid) == 49,
          "fdb key matches programmed UC_SVL_FID=49");
    check(mutex_lock_depth == 0, "mutex balanced after case 1");

    /* Case 2: No SVL bridge (standalone or VLAN-aware only) programs UC_SVL_FID = 0 */
    init_priv(&priv, &map);
    map.vlan_ctrl = 0x20U | (49U << 6);
    priv.ds.ports[8].user = &dev8;
    mutex_lock(&priv.table_lock);
    ret = rtl9303_apply_bridge(&priv);
    mutex_unlock(&priv.table_lock);
    check(ret == 0 && map.vlan_ctrl == 0x20U,
          "standalone switch clears 0x82d4 UC_SVL_FID to 0");

    init_priv(&priv, &map);
    map.vlan_ctrl = 0x20U | (49U << 6);
    priv.ds.ports[8].user = &dev8;
    ret = rtl9303_bridge_join(&priv.ds, 8, b1_aware, &tx_fwd, NULL);
    check(ret == 0 && map.vlan_ctrl == 0x20U,
          "VLAN-aware only bridge clears 0x82d4 UC_SVL_FID to 0");

    /* Case 3: 1 VLAN-aware bridge (1) + 1 VLAN-unaware bridge (2) programs UC_SVL_FID = 50 */
    init_priv(&priv, &map);
    priv.ds.ports[8].user = &dev8;
    priv.ds.ports[20].user = &dev20;
    ret = rtl9303_bridge_join(&priv.ds, 8, b1_aware, &tx_fwd, NULL);
    check(ret == 0, "first aware bridge join succeeds");
    ret = rtl9303_bridge_join(&priv.ds, 20, b2_unaware, &tx_fwd, NULL);
    check(ret == 0, "second unaware bridge join succeeds alongside aware bridge");
    fdb_probe.bridge = 2;
    check(map.last_mask == GENMASK(17, 6) &&
          map.last_val == (50U << 6) &&
          map.vlan_ctrl == (0x20U | (50U << 6)),
          "aware bridge 1 + unaware bridge 2 programs UC_SVL_FID=50");
    check(rtl9303_fdb_key(&priv, &fdb_probe, priv.vlan_offload, &hw_vid) == 50,
          "fdb key for bridge 2 matches UC_SVL_FID=50");

    /* Case 4: Joining a 2nd simultaneous VLAN-unaware bridge returns -EOPNOTSUPP without mutating state */
    init_priv(&priv, &map);
    priv.ds.ports[8].user = &dev8;
    priv.ds.ports[20].user = &dev20;
    ret = rtl9303_bridge_join(&priv.ds, 8, b1_unaware, &tx_fwd, NULL);
    check(ret == 0, "first unaware bridge join succeeds");
    u32 saved_ctrl = map.vlan_ctrl;
    int saved_writes = map.vlan_ctrl_writes;
    ret = rtl9303_bridge_join(&priv.ds, 20, b2_unaware, &tx_fwd, NULL);
    check(ret == -EOPNOTSUPP, "second unaware bridge join rejected with -EOPNOTSUPP");
    check(priv.ports[20].bridge == 0 && !priv.ports[20].filtering,
          "rejected bridge join leaves port 20 unmodified");
    check(map.vlan_ctrl == saved_ctrl && map.vlan_ctrl_writes == saved_writes,
          "rejected bridge join leaves 0x82d4 unmodified");
    check(mutex_lock_depth == 0, "mutex balanced after rejected join");

    /* Case 5: Disabling vlan_filtering on a 2nd bridge while bridge 1 is unaware returns -EINVAL */
    init_priv(&priv, &map);
    priv.ds.ports[8].user = &dev8;
    priv.ds.ports[20].user = &dev20;
    priv.ds.ports[24].user = &dev24;
    struct dsa_bridge b2_aware = { .num = 2, .dev = &br1_aware };
    ret = rtl9303_bridge_join(&priv.ds, 8, b1_unaware, &tx_fwd, NULL);
    check(ret == 0, "bridge 1 unaware setup ok");
    ret = rtl9303_bridge_join(&priv.ds, 20, b2_aware, &tx_fwd, NULL);
    check(ret == 0, "bridge 2 aware setup ok");
    saved_ctrl = map.vlan_ctrl;
    saved_writes = map.vlan_ctrl_writes;
    ret = rtl9303_vlan_filtering(&priv.ds, 20, false, NULL);
    check(ret == -EINVAL, "disabling vlan_filtering on 2nd bridge returns -EINVAL");
    check(priv.ports[20].filtering == true,
          "rejected vlan_filtering keeps port 20 filtering=true");
    check(map.vlan_ctrl == saved_ctrl && map.vlan_ctrl_writes == saved_writes,
          "rejected vlan_filtering leaves 0x82d4 unmodified");
    check(mutex_lock_depth == 0, "mutex balanced after rejected vlan_filtering");

    /* Case 6: Shared FID vid=0 and vid=1 deletion keeps hardware FDB entry until last sibling removed */
    init_priv(&priv, &map);
    priv.ds.ports[8].user = &dev8;
    ret = rtl9303_bridge_join(&priv.ds, 8, b1_unaware, &tx_fwd, NULL);
    check(ret == 0, "bridge 1 unaware setup for FDB test ok");
    const u8 gw_mac[ETH_ALEN] = { 0x78, 0x67, 0x0e, 0xaf, 0xca, 0x4f };
    struct dsa_db db = { .type = DSA_DB_BRIDGE, .bridge = { .num = 1 } };
    ret = rtl9303_fdb_update(&priv.ds, 27, gw_mac, 0, db, true);
    check(ret == 0 && fdb_write_calls == 1, "add gw_mac vid=0 writes hardware FDB");
    ret = rtl9303_fdb_update(&priv.ds, 27, gw_mac, 1, db, true);
    check(ret == 0 && fdb_write_calls == 2, "add gw_mac vid=1 writes hardware FDB");
    ret = rtl9303_fdb_update(&priv.ds, 27, gw_mac, 1, db, false);
    check(ret == 0 && fdb_del_calls == 0,
          "deleting vid=1 keeps hardware FDB entry while vid=0 remains");
    ret = rtl9303_fdb_update(&priv.ds, 27, gw_mac, 0, db, false);
    check(ret == 0 && fdb_del_calls == 1 && last_fdb_del_key == 49 &&
          last_fdb_del_port == 27 && ether_addr_equal(last_fdb_del_addr, gw_mac),
          "deleting last sibling vid=0 removes hardware FDB entry for FID 49");
    check(mutex_lock_depth == 0, "mutex balanced after FDB delete test");

    return failures != 0;
}
'''


def extract_macro(text: str, name: str) -> str:
    match = re.search(rf'^#define\s+{name}\b.*$', text, re.MULTILINE)
    if not match:
        raise SystemExit(f'macro {name} not found')
    return match.group()


def extract_function(text: str, name: str) -> str:
    match = re.search(rf'^static [^\n]+\b{name}\([^\n]*\n.*?^}}',
                      text, re.MULTILINE | re.DOTALL)
    if not match:
        raise SystemExit(f'function {name} not found')
    return match.group()


def main(arg: str) -> None:
    source = Path(arg)
    if source.is_dir():
        source /= DRIVER
    text = source.read_text()

    macros = '\n'.join(extract_macro(text, m) for m in MACROS)
    funcs = '\n\n'.join(extract_function(text, f) for f in FUNCTIONS)
    forward = 'static int rtl9303_apply_bridge(struct rtl9303 *priv);\n'

    with tempfile.TemporaryDirectory(prefix='cr1000a-rtl9303-svl-') as directory:
        c_file = Path(directory) / 'test.c'
        binary = c_file.with_suffix('')
        c_file.write_text(f'{macros}\n{FIXTURE}\n{forward}\n{funcs}\n{CASES}')
        compiler = shlex.split(os.environ.get('CC', 'cc'))
        subprocess.run([*compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        str(c_file), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} OPENWRT_SOURCE_DIR_OR_DRIVER_FILE')
    main(sys.argv[1])
