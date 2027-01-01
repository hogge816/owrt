# CR1000A Wi‑Fi ↔ LAN 硬件卸载：最优方案复核

状态：**设计结论；第 1 阶段补丁已写（`Patches/CR1000A-PPE-XLATE/007-rtl9303-bridge-domain-tx-vid.patch`），仅通过离线测试，未上机**。2027‑01‑01 依据源码复核：`openwrt-ppe-nss@b7da1285af`（`ppe_v1`，即本分支 `cr1000a-ppe-xlate` 的基线）与 `VIKINGYFY/immortalwrt@f6c4d786b6`（两者的 `rtl9303-dsa.c` 逐字节相同）。旧稿基于 `23a1cd30`，其中“NSS 每侧只能一个 VID、方案 A 有泛洪风险”的结论已被上游后续提交推翻，见 §5。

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

### 3.3 PPE（`ppe_l2.c` / `ppe_switchdev.c` / `ppe_lane.c`）

1. **聚合 conduit**：当某桥的一个 RTL9303 用户口满足 §4 全部条件时，把其 conduit 端口（swport5）加入 `b->ports` 与 `ppe_vlan_find(b,0)->ports`，使 `ppe_lane_bridge()` 为真。需要旁听 DSA 用户口的 `CHANGEUPPER`、STP、flags、FDB/MDB 的 switchdev 事件（通知链是全局的，返回 `NOTIFY_DONE` 即不干扰 DSA 自己的处理）。**冲突（2027‑01‑01 复核）**：`ppe_l2_dsa_end()` 要求 conduit `!port->l2.br && !port->l2.lag`，置 `br` 后路由流的 DSA end 直接 `-ENODEV`。聚合模式必须给该检查开豁免或改走独立路径，并回归 LAN↔WAN 路由卸载。
2. **入向**：`ppe_l2_dsa_apply()` 中聚合成员的 XLT 规则把 VSI 指向**桥 VSI**，仍不剥 `0xe..`，这样送 CPU 的帧保留 per‑port 标识；`entered_svid[]` 已按流记录 S‑VID，`ppe_rx_unroute()` 继续能还原。**冲突**：现有每口专属 VSI 同时是路由流的入向 VSI（`ppe_l2_dsa_end()` 的 `end->vsi`），一条 XLT 规则只能给一个 VSI，折叠到桥 VSI 会让按专属 VSI 建的路由流不再命中。聚合前必须先解决“桥接查桥 VSI、路由查专属 VSI”的双域查找，或把 LAN 入向路由流改建到桥 VSI 并验证隔离。**LAN→Wi‑Fi 剥 tag（原稿遗漏）**：带 `0xe..` 的桥接帧命中 Wi‑Fi lane 时，`ppe_lane_takes()` 因 `EDMA_PH_STAG` 拒绝 lane 快路径，帧回落协议栈由 tag 驱动剥离后软件转发——不会断流，但也没有卸载，§3.3 的目标落空。必须二选一：XLT 对聚合成员 `s_vid_cmd=DEL`（代价是送 CPU 的帧失去 per‑port 标识，与本条原意冲突），或在 `ppe_rx_lane()` 对聚合桥的 `0xe..` 帧做 4 字节剥离并放行 `ppe_lane_takes()`（保留 CPU 路径标识，推荐）。
3. **出向**：每个桥 VSI 一条 EG_XLT 规则（索引=VSI，`ports=BIT(5)`），动作 `s_vid_cmd=SET`、`s_vid=bridge_vid`。**规则字段必须写全**：`vsi_en=1, vsi=桥VSI, vsi_valid=1, s_fmt=PPE_FMT_UNTAGGED`（参照 `ppe_iface_tag_apply()`）。只写 ports 会误伤带 `0xf..` 的定点单播与 Linux 桥复制的广播/未知单播（被覆写成 `0xd..` 后按 profile 7 处理，ARP 可断）；路由流命中帧模型上不受 EG 规则影响（`ppe_model_l2_edit()` 的 `!hit` 条件），但硬件行为未实测，见 §7。
4. **泛洪**：桥 VSI 的 `uuc/umc/bc` 掩码**排除 swport5**（`ppe_l2_flagged()`）。未知单播、广播、组播仍由 Linux 桥通过 per‑port `0xf..` 复制，避免重复。
5. **FDB**：swport5 关闭硬件学习，只同步静态项——来源是 Linux 桥里端口属于该 conduit 的 FDB。PPE 未命中走 CPU 是安全方向；但 **PPE 命中而 RTL9303 未命中**时靠 §3.1(2) 的 profile 7 泛洪兜底（不是丢弃），代价是泛洪泄漏面与可能的重复帧。两边 FDB 同源于 Linux 桥、老化通知同源，竞态窗口小但不为零；§6 第 2 步注入老化时必须覆盖这一方向。
6. `ppe_way()`/`ppe_lane_knows()` 对 Wi‑Fi lane 的现有判断（`BR_ISOLATED` 不卸载、源地址须已知）原样生效。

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
1. **仅交换机（补丁 007，已实现）**：不需要 PPE，可独立验证。启动后 `dmesg | grep 'bridge TX VID'` 应出现 `0xd21`（交换机 1、Linux 桥号 1；桥号可能是 1～3）。然后在 SoC 上用 VLAN 设备发 `0xd..` 单播帧（`0xd21` = 3361），在各 LAN 主机上抓包：
   ```sh
   ip link add link swport5 name t.d21 type vlan proto 802.1ad id 3361
   ip link set t.d21 up; ip addr add 10.99.0.1/24 dev t.d21
   ip neigh replace 10.99.0.2 lladdr <LAN 主机 MAC> dev t.d21 nud permanent
   ping -c3 -I t.d21 10.99.0.2      # 测完 ip link del t.d21
   ```
   判定：已学到的目的 MAC 只到目标口；FDB 未命中时的泛洪范围（预期仅桥内 LAN 口）；把 STP 置 blocking、置 `BR_ISOLATED`、关闭学习、开 VLAN filtering 后日志出现 `released` 且该 VID 不再转发；`0xf..` 路径、LAN↔LAN 硬件交换、IVC 行为不变。VLAN 设备会改变 swport5 的 PPE 上层状态，只在测试固件上做，测完删除。
2. **PPE 聚合**：实现 §3.3 的 1～5，先只验证 LAN↔LAN 之外的主机↔LAN 桥接流量与 FDB 同步；注入 FDB 老化、MAC 漂移，确认只会回落软件。
3. **Wi‑Fi lane**：同一客户端分别测 Wi‑Fi↔WAN 与 Wi‑Fi↔`lan1`，再测 `lan2/3`、`moca`。对照 `ppe_flow`/lane 计数与 `Scripts/cr1000a_nss_evidence.py` 的思路核对“确实走了硬件”。
4. **安全回归**：AP isolation、访客隔离、IGMP 组播、VLAN 隔离、未知单播 0 泄漏（抓包）。
5. **通过条件**：吞吐 ≥ 软件基线，CPU 明显下降，且第 4 步全过；否则保持 §R。

## 7. 未解决项

- `EG_XLT` 对 swport5 的 S‑VID SET 与 `EG_VSI_TAG` 的交互，硬件行为尚无实测。
- 共享 TX VID 上 FDB 未命中是否确实泛洪到桥内 LAN 口、且不回到 CPU，需在硬件上确认（§6 第 1 步）。若泛洪到 CPU，`tag_rtl9303_8021ad` 会因 VID 不是 `0xe..` 而丢弃，不会造成重复。
- PPE 旁听 DSA 用户口 switchdev 事件的时序（DSA 与 PPE 通知器的先后）需要在 RTNL 下验证。
