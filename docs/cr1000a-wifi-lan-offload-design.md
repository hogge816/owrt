# CR1000A Wi‑Fi ↔ LAN NSS 卸载：可行性与方案（未实机验证）

基线：`VIKINGYFY/immortalwrt@23a1cd30`（6.18.60）。本文依据源码阅读，**没有任何一项在硬件上验证过**。不启用、不提交任何实验性卸载代码。

## 为什么当前做不到

1. `nss_iface_bind()` 只登记 conduit 为 SoC 的 DSA 口（`swport5`/`swport6`）。`lan1/2/3/moca` 的 conduit 是 RTL9303 级联口，没有 NSS 接口号，`nss_flow_ifnum()` 返回 `-ENODEV`；bridge 流记 `NSS_BR_PORT`，routed 流在 `nss_flow_take_dir()` 被拒绝。
2. RTL9303 DSA 驱动（`rtl9303-dsa.c`）故意使用**两种不同的服务 VID**：
   - 入向（交换机→SoC）`0xe00|(sw<<5)|port`：成员 = 该口 + CPU 口 + 同桥其他口，FID = 桥 FID，`RTL9303_PROFILE`（组播只给 CPU）。这是硬件 L2 交换（LAN↔LAN）所依赖的。
   - 出向（SoC→交换机）`0xf00|(sw<<5)|port`：成员仅 = 该口 + CPU 口，FID 0 不共享，`RTL9303_TX_PROFILE`。注释写明“CPU 发出的帧绝不能在桥 FID 里查表，广播也只到这一个口”。
3. NSS 规则每侧只有一个 VLAN 槽，`nss_flow_encap_get()` 取“另一方向 push 的 tag”，即每侧**收发同一个 tag**。LAN 侧需要收 `0xe38`、发 `0xf38`，规则表达不了。固件是闭源的，规则格式不能改。

## 候选方案

### A. 让 NSS 两个方向都使用入向 VID（`0xe..`）
- NSS 往交换机发 `0xe38` 帧，交换机在桥 FID 内按目的 MAC 查表，单播到目的口；符号上满足“每侧对称一个 tag”。
- 需要改动：
  1. `nss_iface_bind()`/`nss_flow_ifnum()`：把 RTL9303 子口映射到其 conduit 对应的 `swport5`（`core->iface[5]`），并要求 `phys_armed` 包含该口；
  2. `nss_flow_encap_get()`：对级联子口用 `0x88a8` + `0xe00|(sw<<5)|port` 作为该侧 tag，忽略 FLOW 动作里的 push；
  3. 目的 MAC 在交换机 FDB 中必须是静态/已学到的指向该口。FDB 项老化或未学到时，帧会在 `0xe..` VLAN 内泛洪到同桥其他 LAN 口和 CPU（出向 VLAN 的隔离设计就是为避免它）。需要卸载时通过 DSA 安装静态 FDB，或在卸载前核对 FDB，并在 FDB 变动时撤规则。
- 风险：隔离/访客（`BR_ISOLATED`）、广播/组播语义、FDB 老化、CPU 口 ingress 对 `0xe..` 的接受情况（`0x8260`/`0x82d8` 配置）都未在硬件上确认。NSS 固件是否接受 `0x88a8` 外层 tag 也未确认。

### B. 给 RTL9303 加第三个“NSS 专用”VLAN
- 不可行：入向方向的 tag 由端口 PVID 赋予，无法按“是否 NSS 流”区分；改 PVID 会破坏 LAN↔LAN 硬件交换和现有 PPE 级联。

### C. 修改 NSS 固件规则格式
- 闭源，不可行。

### D. 在 PPE 级联边界做 tag 转换
- 需要 PPE 的 XLT/nexthop 在 Wi‑Fi 流向上做 `0xe..↔0xf..` 转换，PPE 并不负责 Wi‑Fi 流量，需要先证明 NSS→PPE 之间的路径；工作量最大。

## 结论

- **只有方案 A 在理论上可能让 Wi‑Fi↔LAN 走 NSS**，但依赖硬件行为和泛洪风险，必须按下面顺序实机验证；在此之前保持软件转发。
- 满速目标：Wi‑Fi 2×2 HE160 客户端约 1.8 Gbit/s，由射频而非 NSS 上限决定。社区软件转发实测下行约 1.6、上行约 1.2 Gbit/s。

## 实机验证顺序（方案 A）

1. 在 G1/G2 通过后，用 `nss-wifi.general` 开关保证可一键回退软件转发。
2. 单客户端、单 LAN 口（先 `lan1`，再 `lan2/3`），只放行 UDP/TCP 单向流；对照 `flows` 与 `Scripts/cr1000a_nss_evidence.py bridged`。
3. 人为删除 FDB 项、让目的 MAC 老化，观察是否泛洪到其他 LAN 口（抓包）。
4. 验证访客隔离、AP isolation、多播、VLAN 隔离是否保持。
5. 测 NSS 开/关 CPU 占用和吞吐，只有 ≥ 软件基线且 CPU 明显下降才算通过。
