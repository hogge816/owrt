# CR1000A Wi‑Fi ↔ LAN 硬件卸载：最优方案复核

状态：**§3.1 已实机验收通过（VID `0xd01`）；§3.3 已实现为补丁 009，未经实机验证**。2027‑01‑01 依据源码复核：`openwrt-ppe-nss@b7da1285af`（`ppe_v1`，即本分支 `cr1000a-ppe-xlate` 的基线）与 `VIKINGYFY/immortalwrt@f6c4d786b6`（两者的 `rtl9303-dsa.c` 逐字节相同）。旧稿基于 `23a1cd30`，其中“NSS 每侧只能一个 VID、方案 A 有泛洪风险”的结论已被上游后续提交推翻，见 §5。

## 0. 结论

被评估方案：**RTL9303 桥域共享 S‑VLAN + PPE 把 swport5 当物理口直出**。

| 组成 | 判定 | 理由 |
|---|---|---|
| PPE 把 swport5 当作桥的物理口（聚合 RTL9303 所有 LAN 用户口） | **必要，且是唯一能让 Wi‑Fi↔LAN 桥接进硬件的路径** | `ppe_lane_bridge()` 要求桥里至少有一个 PPE 端口（`b->ports != 0`）。CR1000A 的 `br-lan` 只含 `lan1/2/3/moca` 与 Wi‑Fi，全是 DSA 用户口或 lane，所以 Wi‑Fi lane 永远是 `ppe_lane_alone`，只能做路由流，桥接流全走软件 |
| 桥域共享 S‑VID，**收发双向** | **不最优，不可取** | RTL9303 没有 CPU tag，per‑port 的 `0xe00\|(sw<<5)\|port` 是**唯一**的入端口标识。共享后 `tag_rtl9303_8021ad` 无法解复用到 `lanX`，BPDU/LLDP/IGMP 路由口探测/per‑port 统计/`offload_fwd_mark` 全部失效 |
| 桥域共享 S‑VID，**仅 SoC→交换机（TX）方向** | **最优，但必须是“新增的第三类 VID”，不是复用现有 VID** | PPE 的 EG_XLT 能按 (端口, VSI) 统一 SET S‑VID，入向则用 XLT 把多个 per‑port VID 折叠到同一 VSI 且不剥 tag；收发天然不对称，`ppe_v1` 可以表达，NSS 不能 |

因此最优修改是 **“RX 保持 per‑port，TX 新增 per‑bridge VID，PPE 聚合 conduit”**（§3）。它只适用于 `ppe_v1` 线；`main`（NSS）线应走 §5 的现成对称 VLAN，不需要共享 S‑VID。

**本次没有改数据面代码**：Stage 2 基线（lan2/lan3 的 `rtl822x` 修复、LAN↔WAN 9.4 Gbps 路由卸载、Wi‑Fi↔WAN）仍待新固件验证（见 `cr1000a-ppe-xlate-bringup-analysis.md` §8.6），在未确认基线前叠加约 700～1000 行 PPE/交换机改动无法区分故障来源。

## 1. 依据

| 事实 | 出处 |
|---|---|
| 入向 `0xe00\|(sw<<5)\|port`：成员=该口+CPU+同桥其他口，共享桥 FID（`UC_SVL_FID`），profile 7（组播只给 CPU） | `rtl9303-dsa.c` `rtl9303_apply_bridge()` |
| 出向 `0xf00\|(sw<<5)\|port`：成员仅=该口+CPU，不查桥 FID，profile 6 | 同上，注释 “CPU-originated frames must never be looked up in a bridge FID” |
| CPU 口入向 IVC：`0xe..` → `0xf..` 在 FDB 查表**之前**改写；原 `0xf..` 仍被接受 | `rtl9303_ivc_setup()`；DSA 钩子 `port_get_symmetric_vlan`（补丁 `0991`） |
| RTL9303 只有一个全局单播 SVL FID、3 个桥槽；多出来的桥回到 CPU 路径 | `RTL9303_BRIDGES`、`rtl9303_vlan_offload_mask()` |
| 现有级联卸载仅支持**路由流**：每个 DSA 用户口一个专属 VSI + 一条 XLT 规则（匹配 `0xe..`，不剥 tag），出向用 nexthop 的 S‑VID=`0xf..` | `003` 的 `ppe_l2_dsa_apply()` / `ppe_l2_dsa_end()` |
| Wi‑Fi 是 PPE 的 lane（虚拟端口 64+），与桥里“有无 PPE 端口”挂钩 | `ppe_lane.c`、`ppe_l2.c: ppe_lane_bridge()` |
| PPE 容量：VSI 30 个（保留 8 个给桥），XLT_PORT 38 条，EG_XLT_RULE 64 条且按 VSI 编号索引，动作含 `s_vid_cmd/s_vid` | `ppe_soc.c`、`ppe_regs.h`、`ppe_fields.h` |
| 桥开 VLAN filtering 时 RTL9303 回退软件；`BR_FLOOD/BCAST_FLOOD` 必须开 | `rtl9303_vlan_filtering()`、`rtl9303_pre_bridge_flags()` 的 extack |

## 2. 候选方案比较

| 方案 | 硬件路径 | 正确性风险 | 适用数据面 | 结论 |
|---|---|---|---|---|
| **R** 现状：每口 VSI，仅路由流 | 路由 Wi‑Fi↔LAN 已可；桥接不可 | 低 | ppe_v1 | 基线，保留并作为回退 |
| **S** 字面方案：收发都用共享 S‑VID | 桥接可 | **高**：丢失入端口；FDB 未命中即泛洪，绕过 `BR_ISOLATED`/STP | ppe_v1 | 否决 |
| **A** 非对称：RX per‑port + TX per‑bridge 新 VID + PPE 聚合 conduit | 桥接可 | 中，全部可用“拒绝卸载”兜住（§4） | ppe_v1 | **推荐** |
| **N** NSS + 对称 per‑port VLAN（交换机 IVC） | 桥接/路由均可 | 中，依赖闭源固件接受 `0x88a8` | main（NSS） | 见 §5，不用共享 S‑VID |
| **L** 每个 LAN 口当 PPE lane，PPE 只送 CPU | 节省有限，仍走 CPU | 低 | ppe_v1 | 收益不足，不选 |
| **F** PPE ACL 按目的 MAC 选 per‑port `0xf..` | 理论可 | 未知：ACL 容量/动作未验证 | ppe_v1 | 不选 |

## 3. 推荐方案 A 的规格

### 3.1 RTL9303（`rtl9303-dsa.c`）

1. 新增第三类服务 VID `RTL9303_BR_VID_BASE 0xd00 | (sw<<5) | bridge`。它与 RX 校验 `(vid & 0xf00) == 0xe00` 不冲突，必须写入 `reserved_vids`，**绝不能**加入 IVC 规则表（否则又被改写成 `0xf..`）。
2. VLAN 行：成员=桥内全部用户口+CPU，`untagged`=用户口（出口去掉 S‑tag），`shared=true`（走全局 SVL FID），沿用 RX VLAN 的 profile 7。**不**新建 profile：`0x9c60` 各字的含义只能从现有驱动的写法反推，没有资料能证明“全 0=丢弃”。因此该 VID 上 FDB 未命中时，交换机按普通二层行为泛洪到桥内 LAN 口（CPU 是源口，不会回灌）。安全性靠 PPE 侧只在 FDB 命中时才使用该 VID（§3.3），并在第 1 阶段实测泛洪行为。
3. 不启用 CPU 口对该 VID 的源地址学习；Wi‑Fi 客户端 MAC 仍由现有 `rtl9303_fdb_sync()`/`fwd_mask` 路径以静态项维护。
4. 经 `include/linux/dsa/rtl9303.h` 的 `rtl9303_tag_data` 向 PPE 公布 `bridge_vid`（`READ_ONCE`，0 表示不可用）。写 VLAN 行失败时置 0，PPE 即退回 §R。
5. `vlan_filtering`、`BR_ISOLATED`、非转发 STP 状态、多于一个硬件桥：`bridge_vid=0`。

### 3.2 Tag 驱动

`tag_rtl9303_8021ad.c` **不改 RX**。`xmit` 继续发 `0xf..`（慢路径与路由流）。

### 3.3 PPE（`ppe_l2.c` / `ppe_switchdev.c` / `ppe_lane.c` / `ppe_edma_rx.c`）

状态（2027‑01‑02）：Stage 2 基线、§3.1 阶段 1（A–F 全过，实际 VID `0xd01`）、008 XGMAC GPSL 修复均已实机验收，§3.3 已按本节决策实现为补丁 `009-ppe-rtl9303-bridge-aggregation.patch`，**未经实机验证**。三个前置问题的决策如下。

1. **聚合 conduit——合成成员，不置 `port->l2.br`**。原稿把 conduit 加入 `b->ports` 并旁听 DSA 事件；实现改为：`ppe_l2_agg_sync()` 在 RTNL 下从零重算（扫描桥与 lower 设备，事件只负责调度 work），条件全满足时把 conduit 的 bit 置入 `b->ports` 与 untagged VLAN 的 `v->ports`，但 conduit 自身的 `port->l2.br/brport/flags/stp` 保持桥外状态。于是 `ppe_lane_bridge()` 为真（lane 认为桥里有 PPE 端口），而 `ppe_l2_dsa_end()` 的 `!port->l2.br && !port->l2.lag` 检查天然通过，**不需要豁免**，LAN↔WAN 路由卸载路径不改。取舍：合成成员要求逐个审计 `b->ports` 的使用者——`ppe_l2_poll()`/`ppe_bridge_tell()` 改用记录的 `agg_brport`（一个 DSA 用户口）做桥查询，FDB 的 `ppe_brport_ports()` 把聚合用户口映射到 conduit bit。回退：任一条件不满足即整体拆除（清 EG_XLT、摘 bit、DSA 条目 `agg=NULL`），回到方案 R。
2. **双域 VSI——路由流迁到桥 VSI**。一条 XLT 规则只能给一个 VSI，无法双域查找；实现选迁移：聚合时 DSA 入向 XLT 指向桥 VSI（仍不剥 `0xe..`，送 CPU 的帧保留 per‑port 标识），`ppe_l2_dsa_end()` 同步返回桥 VSI，LAN 入向路由流以桥 VSI 为 `src_if` 建流。隔离论证：流表键含 `src_if`，桥接查 FDB、路由查流表，是两张表；该桥 VSI 只属于这一个桥，访客桥/WAN 的域不变；聚合开关切换时旧流因入向 VSI 改变自然不再命中，异常上送后按新域重建。代价：同桥内不同 LAN 口的路由流不再按口区分（桥内本就互通，隔离靠 §4 条件整体回退，不靠 VSI）。出向不变：nexthop 仍带 `0xf..` 定点 S‑VID。
3. **LAN→Wi‑Fi 剥 tag——lane 快路径内剥离**。`ppe_lane_takes()` 只放行 bridged 且 S‑VID 为 `0xe..` 的帧（其余 S‑tag 仍回落协议栈）；`ppe_rx_lane()` 在交给接口前校验 EtherType 为 `0x88a8` 并剥 4 字节。送 CPU 的帧不剥，`tag_rtl9303_8021ad` 行为不变。拒绝 XLT `s_vid_cmd=DEL` 的理由同原稿：会丢 per‑port 标识。
4. **出向 EG_XLT**：桥 VSI 一条规则，`ports=BIT(conduit)`、`vsi_en=1, vsi=桥VSI, vsi_valid=1, s_fmt=PPE_FMT_UNTAGGED, c_fmt=PPE_FMT_ANY`，动作 `s_vid_cmd=SET, s_vid=bridge_vid`（`READ_ONCE(tag_data.bridge_vid)`，0 则不聚合）。带 `0xf..` 的定点单播、Linux 桥复制的广播副本、路由 nexthop 帧都是 tagged，不匹配。路由流命中帧是否受 EG 规则影响仍是模型假设（§7），实机验收必须覆盖 LAN↔WAN 回归。
5. **泛洪与组播**：桥 VSI 的 `uuc/umc/bc` 掩码显式排除 conduit；组播 FDB 项不含 conduit（共享 VID 的 profile 7 只把组播给 CPU）。未知单播/广播/组播只到 CPU，由 Linux 桥按 per‑port `0xf..` 复制，避免重复与泄漏。已知单播才走 conduit+`0xd..`。
6. **FDB 同步**：conduit 永不硬件学习。LAN 主机地址由 Linux 桥 FDB 通知静态同步进 PPE（动态学习项在聚合时也入表，DEL 时删除），Wi‑Fi 客户端沿用 lane 静态项。PPE 命中而 RTL9303 未命中时靠 profile 7 泛洪兜底；老化竞态窗口小但不为零，§6 阶段 2 注入覆盖。MAC 在 LAN↔Wi‑Fi 间漂移靠桥 FDB ADD 更新同一条目。
7. **回退条件（§4 全保留）**：`vlan_filtering`、MST、任一 lower 口 `BR_ISOLATED`/hairpin/proxyarp/neigh-suppress/VLAN-tunnel/locked/MAB、DSA 口 STP 非 forwarding、学习或 `BR_FLOOD/BR_BCAST_FLOOD` 关闭、多于一个含 DSA 口的桥、`bridge_vid==0` 或 `fwd_mask` 未含该口、conduit 非本交换机空闲口、无 VSI/XLT 余量——任一成立不聚合。事件（CHANGEUPPER、switchdev attr/obj）只调度重算，不增量维护状态，避免时序依赖。

### 3.4 预期收益（上界，未测量）

仓库已有软件基线：Wi‑Fi↔LAN 下行约 1.6、上行约 1.2 Gbit/s；2×2 HE160 射频上限约 1.8。因此单客户端上限提升 ≤12%（下行）、≤50%（上行）。ath11k 收包仍在主机，上行实际收益会更小，主要收益是 CPU 余量与多客户端并发。swport5 的 10 Gbit/s 不是瓶颈。

## 4. 必须回退软件转发的条件

以下任一成立，该桥不聚合，保持 §R：`vlan_filtering` 开启；桥内任何 RTL9303 口或 Wi‑Fi 口置 `BR_ISOLATED`；RTL9303 口 STP 非 forwarding；桥不是 RTL9303 唯一硬件桥；`bridge_vid==0`；关闭 `BR_FLOOD/BR_BCAST_FLOOD`；需要 MST 或非 802.1Q 的 VLAN 协议；PPE 无空闲 VSI/EG_XLT。访客桥与 `wan` 不受影响，本来就不在该 SVL FID 内。

## 5. 对旧结论的更正（`main`/NSS 线）

- 旧稿说 LAN 侧需要“收 `0xe38`、发 `0xf38`”，NSS 表达不了。上游 `f6c4d786` 已用 **CPU 口入向 IVC** 解决：SoC 发 `0xe..`，交换机在查 FDB 前改成 `0xf..`，`port_get_symmetric_vlan` 把“每口一个对称 VID”提供给加速器。所以 NSS 线**不需要**共享 S‑VID，也没有 FDB 泛洪问题。
- 本地没有 `nss-wifi-drv` 源码，无法确认 `nss_flow_encap_get()` 是否已使用该钩子。动手前先核对这一点，以及固件是否接受 `0x88a8` 外层 tag。
- 旧稿方案 D“PPE 不负责 Wi‑Fi 流量”对 `ppe_v1` 不成立：Wi‑Fi 是 PPE 的 lane。`ppe_v1` 线上补丁 `0991` 的 `port_get_symmetric_vlan` 目前没有使用者。
- 方案 B（第三个 VLAN）在 NSS 线仍不可行；在 `ppe_v1` 线则正是 §3.1 的 TX VID，因为 PPE 收发可以不对称。

## 6. 分阶段与验收门槛

0. **前置**：Stage 2 基线全部通过——lan1/2/3 均出现并 Up、overlay 为 f2fs、LAN↔WAN 路由卸载跑满、Wi‑Fi↔WAN 正常。另测软件基线 Wi‑Fi↔LAN 的各核 softirq；若在射频上限处仍有明显余量，本项降级为低优先级。
1. **仅交换机（补丁 007，已实机通过）**：实际 VID `0xd01`（ds index 0、桥号 1）。内核 6.18 的 conduit VLAN upper 被 `dsa_conduit_prechangeupper_sanity_check()` 以 `-EBUSY` 拒绝，改用 AF_PACKET 向 `lan-cpu` 注入带 `0x88a8` S‑tag 的原始帧，A–F 六项全过（见 bringup 分析 §9）。原 VLAN 设备方法保留如下仅作记录：
   ```sh
   ip link add link swport5 name t.d21 type vlan proto 802.1ad id 3361
   ip link set t.d21 up; ip addr add 10.99.0.1/24 dev t.d21
   ip neigh replace 10.99.0.2 lladdr <LAN 主机 MAC> dev t.d21 nud permanent
   ping -c3 -I t.d21 10.99.0.2      # 测完 ip link del t.d21
   ```
   判定：已学到的目的 MAC 只到目标口；FDB 未命中时的泛洪范围（预期仅桥内 LAN 口）；把 STP 置 blocking、置 `BR_ISOLATED`、关闭学习、开 VLAN filtering 后日志出现 `released` 且该 VID 不再转发；`0xf..` 路径、LAN↔LAN 硬件交换、IVC 行为不变。VLAN 设备会改变 swport5 的 PPE 上层状态，只在测试固件上做，测完删除。
2. **PPE 聚合（补丁 009，待实机）**：Wi‑Fi↔LAN 已知单播吞吐/CPU 对照软件基线；LAN↔WAN 路由卸载回归（满速率、满长帧）；ARP/广播/未知单播无重复无泄漏（旁观口抓包）；置 `BR_ISOLATED`/STP blocking 后聚合拆除且流量回落软件、恢复后重新聚合；注入 FDB 老化与 MAC 漂移（LAN↔Wi‑Fi 互移），确认只回落不黑洞。
3. **Wi‑Fi lane**：同一客户端分别测 Wi‑Fi↔WAN 与 Wi‑Fi↔`lan1`，再测 `lan2/3`、`moca`。对照 `ppe_flow`/lane 计数与 `Scripts/cr1000a_nss_evidence.py` 的思路核对“确实走了硬件”。
4. **安全回归**：AP isolation、访客隔离、IGMP 组播、VLAN 隔离、未知单播 0 泄漏（抓包）。
5. **通过条件**：吞吐 ≥ 软件基线，CPU 明显下降，且第 4 步全过；否则保持 §R。

## 7. 未解决项

- `EG_XLT` 对 swport5 的 S‑VID SET 与 `EG_VSI_TAG` 的交互，硬件行为尚无实测。
- ~~共享 TX VID 上 FDB 未命中泛洪范围~~ 已实机确认：泛洪到桥内 LAN 口（§9 测试 C）。
- EG_XLT 对路由流命中帧（nexthop 带 `0xf..`）是否确实不改写，需实机以 LAN↔WAN 满速率回归确认；模型假设见 §3.3(4)。
- PPE 在桥 VSI 内对 conduit 入向帧是否硬件学习源地址（端口学习位为 0、VSI learn 开）未实测；若学习，与静态同步项的冲突行为需观察。
- 聚合重算只由事件调度 work、在 RTNL 下扫描，通知器先后不再影响正确性；但 `bridge_vid` 发布与 work 执行的竞态靠后续事件/重算收敛，STP/隔离切换的收敛时间需实机观察。
