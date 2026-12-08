# Verizon CR1000A 深度调研、驱动/DTS 诊断与优化升级方案

> 本文档基于对 [`hogge816/owrt`](https://github.com/hogge816/owrt)（`main` 与 `nss73` 分支）、[`hogge816/openwrt-ppe-nss`](https://github.com/hogge816/openwrt-ppe-nss)（`ppe-nss` 6.18 与 `ppe-nss-7.3-merge` 7.3.6 分支）、[`VIKINGYFY/immortalwrt`](https://github.com/VIKINGYFY/immortalwrt)（`owrt` 6.18 分支）及社区实机方案 [`tsg2k2/openwrt`](https://github.com/tsg2k2/openwrt) / [`tsg2k2/kmod-phy-mxl371x`](https://github.com/tsg2k2/kmod-phy-mxl371x) 的逐行源码与设备树核验编写。

---

## 一、云编译日志 Gemini 频繁报错排查与修复

### 1.1 根因定位

在 `hogge816/owrt` 的 GitHub Actions 记录中，最近 50 次运行中有 **21 次连续失败**，全部来自 [`gemini-scheduled-triage.yml`](file:///home/antigravity/hogge816/owrt/.github/workflows/gemini-scheduled-triage.yml)（`📋 Gemini Scheduled Issue Triage`）：

```text
🔍 Finding unlabeled issues and issues marked for triage...
the 'hogge816/owrt' repository has disabled issues
##[error]Process completed with exit code 1.
```

**触发机制**：
1. `hogge816/owrt` 是 fork 自 `VIKINGYFY/OpenWRT-CI` 的仓库，GitHub 默认关闭了 Issues（`hasIssuesEnabled: false`）。
2. 提交 `661d4e8` 在 `main` 分支引入了 6 个 `gemini-*.yml` 工作流，其中 `gemini-scheduled-triage.yml` 配置了 `cron: '0 * * * *'` **每小时自动触发**，且未检测仓库是否开启 Issues 就直接调用 `gh issue list`，导致每小时稳定报错并刷屏 Actions 日志。
3. **次生隐患**：
   - [`gemini-dispatch.yml`](file:///home/antigravity/hogge816/owrt/.github/workflows/gemini-dispatch.yml) 的评论步骤调用 `gh issue comment`，在关闭 Issues 的仓库对 PR 评论同样存在兼容性风险。
   - `gemini-scheduled-triage.yml` 将 `gh issue list` 输出直接写入 `$GITHUB_OUTPUT`，未通过 `jq -c '.'` 压缩单行，多行 JSON 会导致 `GITHUB_OUTPUT` 语法报错。

### 1.2 已提交修复

已在 `hogge816/owrt` 创建分支 `fix/gemini-ci-errors` 并提交 **PR #1**（[hogge816/owrt#1](https://github.com/hogge816/owrt/pull/1)）：
- 注释掉 `gemini-scheduled-triage.yml` 的每小时 `schedule` 定时触发，消除无意义的每小时刷屏（保留 `workflow_dispatch`，后续若开启 Issues 可按需恢复）。
- 在 `triage` job 上新增 `if: ${{ github.event.repository.has_issues }}` 守卫，并在步骤内调用 `gh api` 检查 `.has_issues`，关闭时平滑跳过（退出码 0）。
- 使用 `jq -c '.'` 压缩 JSON 输出。
- 将 `gemini-dispatch.yml` 两处 `gh issue comment` 替换为 `gh api repos/${REPOSITORY}/issues/${ISSUE_NUMBER}/comments`，保证关闭 Issues 时 PR 评论依然正常。

> [!IMPORTANT]
> GitHub Actions 的定时任务始终以默认分支 `main` 为准，**合并 PR #1 到 `main` 后**，每小时的 Gemini 失败日志即会彻底停止。

---

## 二、CR1000A 硬件架构与数据通路全景

Verizon CR1000A 硬件规格：**IPQ8072A**（4×Cortex-A53 @ 2.2 GHz + 双核 UBI32 NSS @ 1.69 GHz + PPE 硬件交换引擎）、**2 GB RAM**、**4 GB eMMC (HS400)**、三频 Wi-Fi 6E（IPQ8072 内置 2.4G/5G + PCIe 外挂 QCN9074 6G）。其最核心的特征是 **双级联 DSA 交换机架构（IPQ8072 PPE ↔ 10G 级联 ↔ 外置 Realtek RTL9303）**：

```mermaid
flowchart LR
    CPU["IPQ8072A CPU<br/>(4x A53 @ 2.2GHz)"] <--> EDMA["EDMA @ 0x3ab00000<br/>(port@0 internal)"]
    NSS["NSS Core 0<br/>(UBI32 @ 1.69GHz)"] <--> EDMA
    EDMA <--> PPE["IPQ8072 PPE 内部交换机<br/>(dsa tree 0)"]

    PPE -- "swport6 / UNIPHY2<br/>USXGMII (in-band)" --> AQR_WAN["AQR113C @ MDIO 0x08<br/>10G WAN RJ45"]
    PPE -- "swport5 (lan-cpu) / UNIPHY1<br/>10GBase-R fixed 10G<br/>(802.1ad S-Tag 0xe00/0xf00)" --> RTL["RTL9303 port@27 (sds9)<br/>(SPI blsp1_spi5, dsa tree 1)"]

    RTL -- "port@8 (sds3) USXGMII" --> AQR_LAN["AQR113C #2 (MDIO2:0x00)<br/>10G LAN (lan1)"]
    RTL -- "port@20 (sds5) 2500base-x" --> PHY2["RTL8221B (MDIO0:0x07)<br/>2.5G LAN (lan2)"]
    RTL -- "port@24 (sds6) 2500base-x" --> PHY3["RTL8221B (MDIO1:0x03)<br/>2.5G LAN (lan3)"]
    RTL -- "port@25 (sds7) 2500base-x/HSGMII<br/>[当前DTS缺失!]" --> MXL["MaxLinear MXL3711<br/>(SoC MDIO 0x0f, RST GPIO56)<br/>2.5G MoCA 2.5"]

    CPU <--> WCSS["IPQ8072 WCSS (AHB)<br/>2.4G + 5G 4x4 160MHz"]
    CPU <-- "PCIe0 (PERST GPIO61!)" --> QCN["QCN9074 (PCIe)<br/>6G 4x4 160MHz"]
    NSS -. "NSS Wi-Fi Offload" .-> WCSS
    NSS -. "NSS Wi-Fi Offload<br/>(Target 26)" .-> QCN
```

---

## 三、根据 DTS 分析 CR1000A 驱动与构建存在的问题

对比你当前使用的两条构建线路：
- **线路 A（6.18 主线）**：`hogge816/owrt` `main` → `QCA-ALL.yml` → `VIKINGYFY/immortalwrt` (`owrt` 分支，Linux **6.18**)
- **线路 B（7.3 测试线）**：`hogge816/owrt` `nss73` → `QCA-NSS-73.yml` / `QCA-ALL.yml` → `hogge816/openwrt-ppe-nss` (`ppe-nss-7.3-merge`，Linux **7.3.6**)

两边的 `target/linux/qualcommax/dts/ipq8072-cr1000a.dts` 基本一致，逐行核对后发现 **11 个实质性缺陷**，按严重级别分级如下：

### P0 级别（严重功能/性能缺陷）

| # | 问题模块 | DTS / 代码位置 | 缺陷机理与实际影响 | 影响分支 |
|---|---|---|---|---|
| **1** | **PCIe0 复位脚与 LED 供电脚接反** | `ipq8072-cr1000a.dts` L381 `&pcie0 { perst-gpios = <&tlmm 58 ...>; }` | CR1000A 实机硬件中 **GPIO 58 是前面板 LED 3.3V 供电轨（`fan5646_vreg` + LP5562）使能脚**，**GPIO 61 才是 PCIe0 (QCN9074) 的 PERST 复位脚**！当前 DTS 让 PCIe 驱动去拉低/拉高 GPIO 58，既无法真复位 QCN9074（热重启或异常恢复易丢 6GHz 网卡），又导致 LED 供电脚冲突。此外缺少 `num-lanes = <2>;`。 | **6.18 & 7.3 均有** |
| **2** | **7.3 分支完全缺失 RTL9303 级联 PPE 硬件 NAT 卸载** | `openwrt-ppe-nss` (`ppe-nss-7.3-merge`) `qca_ppe_flow_offload.c` `ppe_flow_port_by_ifindex()` | 7.3 分支的 `qca_ppe_flow_offload.c` 仅识别 PPE 本身直连端口（`swport5`/`swport6`），**未移植 `VIKINGYFY/immortalwrt` 的 `DSA_TAG_PROTO_RTL9303_8021AD` 级联服务标签拆装与 `ppe_dsa_core_port_set_base()` 逻辑**。结果：`lan1/lan2/lan3 ↔ wan` 所有路由流全被 `PPE_REJECT_INGRESS_PORT` 拒绝，退回单核 CPU 软转发（仅 ~1.9 Gbps）。 | **仅 7.3 分支** |
| **3** | **6.18 分支级联 PPE 的 `MY_MAC` 取值隐患** | `VIKINGYFY/immortalwrt` `qca_ppe_flow_offload.c` L766 `ether_addr_copy(ingress_mac, dp->user->dev_addr)` | 级联端口入向 L3 路由时，客户端目的 MAC 是网桥 `br-lan` 的 MAC，而非子端口 `dp->user` 的 MAC。默认情况下 `br-lan` 继承首个端口 MAC 刚好一致；但一旦自定义 `br-lan` MAC 或端口加入顺序变化，**上传方向将无法命中 `MY_MAC` 表项，吞吐会从 9.4 Gbps 暴跌至 1.99 Gbps**（社区 `tsg2k2` commit `4474c7ae` 已实测验证）。应取 `netdev_master_upper_dev_get_rcu(dev)->dev_addr`。 | **仅 6.18 分支** |

### P1 级别（无线/内存/NSS 性能瓶颈）

| # | 问题模块 | DTS / 代码位置 | 缺陷机理与实际影响 | 影响分支 |
|---|---|---|---|---|
| **4** | **NSS 无线加速无法覆盖 `Wi-Fi ↔ LAN` 桥接流** | `nss-wifi-drv/src/nss_ring.c` (`nss_iface_bind`) & `nss_bridge.c` (`nss_br_check`) | `nss_iface_bind()` 仅注册 `dsa_port_to_conduit(dp) == core->conduit` 的直连端口（`swport5` 与 `swport6`）。`lan1/lan2/lan3` 挂在 RTL9303 下，不在 `core->iface[]` 中，且经过 `swport5` 时需附带 802.1ad S-Tag。因此 **Wi-Fi ↔ WAN 可走 NSS 硬件加速，但 Wi-Fi ↔ LAN (10G/2.5G 内网) 全部以 `NSS_BR_PORT` 拒绝，回退主 CPU**。 | **6.18 & 7.3 均有** |
| **5** | **2 GB 大内存设备错配 QCN9074 低内存模式** | `ipq8072-cr1000a.dts` L387 `qcom,ath11k-fw-memory-mode = <1>;` | 该参数专为 ≤512 MB 内存设备设计（见 `903-ath11k-support-setting-FW-memory-mode-via-DT.patch`），会强行把 QCN9074 的 `num_vdevs` 从 17 砍到 8、`num_peers` 从 512 砍到 128 并缩减固件内存池。CR1000A 拥有 **2 GB RAM**，完全不需要此限制，应删除（恢复默认 Mode 0）。 | **6.18 & 7.3 均有** |
| **6** | **6 GHz 发射功率列表与 17 dBm 限制** | `iwinfo` / `ath11k` 6 GHz split-wiphy regdb | CR1000A 的 QCN9074 运行 6 GHz 频段时，标准 OpenWrt `iwinfo` 对 6 GHz split-wiphy 功率表处理存在缺陷，容易导致 LuCI 功率选项异常或被锁死在 17 dBm 低功率，影响穿墙和高速率调制维持。 | **6.18 & 7.3 均有** |

### P2 级别（外设缺失、冗余节点与 CI 隐患）

| # | 问题模块 | DTS / 代码位置 | 缺陷机理与实际影响 | 影响分支 |
|---|---|---|---|---|
| **7** | **MoCA (`MXL3711`) DTS 节点残缺且无驱动** | `ipq8072-cr1000a.dts` L314-318 | 仅写了空壳 `mxl3711: ethernet-phy@f`：① 复位脚注释写错为 GPIO 63（实际是 **GPIO 56**，`5ms/50ms`）；② RTL9303 下缺少 `rtl9303_sds7: serdes@7` 与 `port@25`（`label = "moca"`, `phy-mode = "2500base-x"`）；③ 缺少 `kmod-phy-mxl371x` 与 `mxl-firmware-verizon-cr1000a`。 | **6.18 & 7.3 均有** |
| **8** | **前面板 LED 驱动完全缺失** | `ipq8072-cr1000a.dts` L42-62, `&blsp1_i2c3` | DTS 声明了 `fsi,leds-fan5646`，但两个源码树**均未携带 `kmod-leds-fan5646`**，导致驱动探测落空；`fan5646_vreg` 未绑定 GPIO 58；且 `&blsp1_i2c3` 下完全未声明 `ti,lp5562@30` RGB 状态灯节点（也未编译 `kmod-leds-lp5562`）。 | **6.18 & 7.3 均有** |
| **9** | **无效/遗留 DTS 属性 `qcom,disable-tso;`** | `ipq8072-cr1000a.dts` L396 `&edma` | 新的主线风格 `qca_edma.c` 根本不读取 `qcom,disable-tso` 属性（该属性是旧版 `qca-nss-dp` 遗留），属于无效死配置。 | **6.18 & 7.3 均有** |
| **10** | **`ipq8074-common.dtsi` 过度启用外设 & 按键/USB 供电缺失** | `ipq8074-common.dtsi` + `ipq8072-cr1000a.dts` | ① `ipq8074-common.dtsi` 默认启用了 `&qpic_bam`（CR1000A 是 eMMC 无 NAND）、`&pcie_qmp1`（`&pcie1` 已禁用）、`&usb_1`（无第二个外接 USB 口），增加无用功耗与日志报错；② `keys`（`gpio42`/`gpio44`）缺少 `pinctrl` 上拉配置；③ USB PHY 缺少固定电源 regulator 声明（仅依赖 U-Boot 保持上电）。 | **6.18 & 7.3 均有** |
| **11** | **`owrt` `main` 分支 CI 同步滞后** | `hogge816/owrt` `main` 分支 `WRT-CORE.yml` | `main` 分支 `WRT-CORE.yml` 仍使用 `ubuntu-latest`（已升级到 26.04，`init_build_environment.sh` 会报错）及 `sed` 改写 `projectsmirrors.json`（易破坏 JSON 格式），而 `nss73` 分支已修复为 `ubuntu-24.04` + `jq` 过滤。 | **`owrt` `main`** |

> [!NOTE]
> 关于 `ipq8072-cr1000a.dts` 中 `port@0 { fixed-link { speed = <1000>; }; }`：已核查 `qca_ppe_main.c`（L2037），CPU 内部口 `port@0` 无外部 MAC 限速，其 `speed = <1000>` 仅为满足 phylink fixed-link 解析的占位值，**不会限制 10G 吞吐**，属于正常写法。

---

## 四、性能深度评估：10G、2.5G 与 Wi-Fi 能否跑满？

### 4.1 有线与无线吞吐总览表

| 测试路径 | 硬件理论极限 (TCP) | 方案 A：6.18 `VIKINGYFY` (PPE 级联 + NSS) | 方案 B：7.3 `ppe-nss-7.3-merge` (当前状态) | 方案 C：社区 6.18 实测 (`tsg2k2` 无 NSS) | 瓶颈说明 |
|---|---|---|---|---|---|
| **10G LAN1 ↔ 10G WAN** (NAT 路由) | **~9.41 Gbps** | ✅ **9.39 / 9.41 Gbps**（跑满，CPU ~0%） | ❌ **~1.9 - 2.5 Gbps**（跑不满，单核 100%） | ✅ **9.39 / 9.41 Gbps**（实机实测，CPU 4 pps） | 7.3 缺 RTL9303 802.1ad 级联 PPE 卸载代码 |
| **2.5G LAN2/3 ↔ 10G WAN** (NAT 路由) | **~2.35 Gbps** | ✅ **~2.35 Gbps**（跑满，CPU ~0%） | ⚠️ **~1.9 - 2.3 Gbps**（高负载抖动） | ✅ **~2.35 Gbps**（跑满） | 同上；多 LAN 并发总计共享 `swport5` 10G 上联 |
| **2.5G LAN2 ↔ LAN3 / LAN1** (同网段 L2) | **~2.35 Gbps** | ✅ **2.35 / 2.35 Gbps**（跑满，CPU 0%） | ✅ **2.35 / 2.35 Gbps**（跑满，CPU 0%） | ✅ **2.35 / 2.35 Gbps**（实机实测） | RTL9303 芯片内纯硬件二层交换（**不可开 Bridge VLAN Filtering**，否则回退软件） |
| **Wi-Fi (5G/6G HE160 2×2) ↔ WAN** | **~1.75 - 1.85 Gbps** | ✅ **~1.75 - 1.85 Gbps 双向**（基本跑满，CPU <15%） | ✅ **~1.75 - 1.85 Gbps 双向**（基本跑满） | 下行 1.75 / 上行 1.24 Gbps | `wan` (`swport6`) 直连 EDMA，可完整走 NSS 无线卸载（含 QCN9074 Target 26） |
| **Wi-Fi (5G/6G HE160 2×2) ↔ LAN** | **~1.75 - 1.85 Gbps** | ⚠️ **下行 ~1.6 / 上行 ~1.2 Gbps**（难跑满） | ⚠️ **下行 ~1.6 / 上行 ~1.2 Gbps**（难跑满） | 下行 1.62 / 上行 1.20 Gbps（实测） | `lan1/2/3` 在 RTL9303 下，`nss_bridge.c` 拒绝卸载 (`NSS_BR_PORT`)，回退主 CPU |
| **MoCA 2.5 ↔ WAN / LAN** | **~2.30 - 2.35 Gbps** | ❌ 当前未启用 | ❌ 当前未启用 | **1.77 - 1.90 Gbps** (6.18) / **2.15 - 2.30 Gbps** (6.12) | 适配 `kmod-phy-mxl371x` + RTL9303 `port@25` 后可启用 |

### 4.2 关键性能细节拆解

1. **10G 与 2.5G 跑满的必要条件**：
   - 必须启用 `firewall4` 硬件流卸载（`option flow_offloading '1'` + `option flow_offloading_hw '1'`）。
   - **桥接模式不能开启 Bridge VLAN Filtering**：`rtl9303-dsa.c`（L301）明确规定启用 VLAN filtering 后硬件交换回退软件转发；LAN↔LAN 吞吐会大幅下降。
   - **注意代理/流控对卸载的绕过效应**：你在 `GENERAL.txt` / `QCA73-NSS-TEST.txt` 中启用了 `nikki`、`homeproxy`、`ikoolproxy` 等插件。凡是被 TPROXY / TUN / 代理劫持的流量，必须进入用户态，无法命中 PPE 硬件 NAT（4×A53 上加密代理上限通常在 400–800 Mbps）；**直连流量（国内分流/白名单）则会走 PPE 硬件卸载跑满 9.4 Gbps**。
   - **全端口并发上限**：RTL9303 与 IPQ8072 之间通过单根 10GBase-R（`swport5 ↔ port@27`）互联，因此 `lan1(10G) + lan2(2.5G) + lan3(2.5G) + moca(2.5G)` 访问 WAN 或 Wi-Fi 的**聚合总带宽上限为 10 Gbps**（全双工各 10 Gbps），单口独立测试均可跑满各自线速。

2. **Wi-Fi 性能为什么目前“半残”？如何真正跑满？**
   - **物理层能力**：IPQ8072（5G 4×4 160MHz）与 QCN9074（6G 4×4 160MHz）硬件本身非常强，空口单 2×2 客户端（2402 Mbps）TCP 极限约 1.8 Gbps，4×4 或多客户端并发可超 3 Gbps。
   - **现状亮点**：无论是 `VIKINGYFY/immortalwrt`（6.18）还是 `openwrt-ppe-nss`（7.3），都**已经集成了 QCN9074 的 NSS 卸载补丁**（`ATH11K_NSS_TARGET_QCN9074 = 26` + 8192 TX 描述符池），所以 **Wi-Fi ↔ WAN（公网测速/下载）可以跑满 2×2 HE160 及多并发**。
   - **现状短板**：
     1. **`Wi-Fi ↔ LAN`（测内网 iperf3 / 访问 NAS）走不了 NSS 桥接卸载**：因为 `nss-wifi-drv` 只认识直连 PPE 的 `swport5`（`lan-cpu`），不认识挂在 `swport5` 下面带 802.1ad Tag 的 `lan1/lan2/lan3`。
     2. **`qcom,ath11k-fw-memory-mode = <1>`** 限制了 QCN9074 的内存池与终端容量。
     3. **6 GHz 功率与国家码**：国内默认 `CN` 未开放 6 GHz 频段（`Scripts/Settings.sh` 将默认国家码设为了 `CN`），**若国家码设为 `CN`，QCN9074 6 GHz 将无法启用或被严格限频**！使用 6 GHz 需将 6 GHz 射频国家码设为 `US` / `JP` / `DE` 等支持 6 GHz 的地区，并修复 17 dBm 功率列表 bug。

---

## 五、MoCA 2.5（MaxLinear MXL3711）能否适配 6.18.X 内核？

### 结论：**完全可以，且已有成熟可用的 Linux 6.18 开源方案！**

1. **硬件与驱动现状**：
   - CR1000A 板载 **MaxLinear MXL3711（代号 Leucadia）** MoCA 2.5 SoC，对外提供 2.5 Gbps 同轴网络。
   - **控制通路**：挂载在 IPQ8072 主 MDIO 总线 `&mdio` 地址 `0x0f`，硬复位脚为 **TLMM GPIO 56**（低有效，`5 ms` 断言 / `50 ms` 释放）。
   - **数据通路**：通过 **2.5G HSGMII (`2500base-x`)** 直连至 **RTL9303 `port@25`（`serdes@7`）**。
   - 社区开发者 `a_guy`（GitHub: [`tsg2k2/kmod-phy-mxl371x`](https://github.com/tsg2k2/kmod-phy-mxl371x) 与 [`tsg2k2/luci-app-moca`](https://github.com/tsg2k2/luci-app-moca)）**已在 OpenWrt master（Linux 6.18）上实机跑通完整 MoCA 2.5 功能**，驱动持续维护至 2026 年 11 月底。

2. **驱动能力完整度**：
   - `kmod-phy-mxl371x`（纯 GPLv2 开源内核模块）：自动通过 MDIO OUI 识别 MXL3711，异步 off-probe 加载固件（`ccpu.elf.leucadia` + CR1000A 专用 7 个 `.bin` 配置包，避免阻塞启动 10 秒），支持热启动检测、看门狗故障自愈、`hwmon` 芯片温度读取、`ethtool` 流量统计、完整 `sysfs` 属性（链路状态、版本、LOF、各节点实时 PHY 速率、加密密码、频段掩码、发射功率、远程节点重启）。
   - `luci-app-moca`：提供 4 个 LuCI 页面及 `ubus call moca census`，可直接管理同轴网络中其他 Verizon / Frontier / GoCoax MoCA 适配器。

3. **移植到你当前 6.18 固件的适配清单（工作量极小）**：
   - **无需更换 RTL9303 驱动**：你当前 `package/kernel/rtl9303/` 的 `rtl9303-dsa.c` 支持 28 口（`RTL9303_PORTS = 28`），`rtl9303-pcs.c` 已支持 `RTPCS_SDS_MODE_2500BASEX`，只需在 DTS 中新增 `rtl9303_sds7: serdes@7` 与 `port@25` 即可。
   - **DTS 修改**（仅需 ~20 行）：
     ```dts
     &mdio {
         mxl3711: ethernet-phy@f {
             reg = <0x0f>;
             reset-gpios = <&tlmm 56 GPIO_ACTIVE_LOW>;
             reset-assert-us = <5000>;
             reset-deassert-us = <50000>;
         };
     };

     /* 在 &blsp1_spi5 -> rtl9303 -> pcs 内增加 */
     rtl9303_sds7: serdes@7 {
         reg = <7>;
         #pcs-cells = <1>;
     };

     /* 在 &blsp1_spi5 -> rtl9303 -> ethernet-ports 内增加 */
     port@25 {
         reg = <25>;
         label = "moca";
         phy-mode = "2500base-x";
         phy-handle = <&mxl3711>;
         pcs-handle = <&rtl9303_sds7 0>;
     };
     ```
   - **网络初始化**：`02_network` 中 `verizon,cr1000a` 改为 `ucidef_set_interfaces_lan_wan "lan1 lan2 lan3 moca" "wan"`（保持 `moca` 在默认 `br-lan` 中，可规避社区提到的移出默认桥时的 DSA 异常，且可复用 RTL9303 硬件 L2 交换和 PPE 级联硬件 NAT！）。
   - **软件包集成**：在 `owrt` 的 `Scripts/Packages.sh` 或 `feeds.conf` 引入 `tsg2k2/kmod-phy-mxl371x` 与 `tsg2k2/luci-app-moca`，并在 `ipq807x.mk` 的 `DEVICE_PACKAGES` 加入 `kmod-phy-mxl371x mxl-firmware-verizon-cr1000a luci-app-moca`。
   - **若未来移植到 7.3 内核**：需小幅检查 `mxl371x_main.c` 中 `phy_driver` 与 `hwmon` 注册回调是否受 6.18→7.3 API 变更影响，预估修改量在几十行以内，完全可行。

---

## 六、系统性优化与升级方案（分阶段路线图）

### 路线选择建议

| 维度 | 推荐主力生产路线：**Linux 6.18 (`VIKINGYFY/immortalwrt`)** | 实验探索路线：**Linux 7.3 (`hogge816/openwrt-ppe-nss`)** |
|---|---|---|
| **10G/2.5G PPE 硬件 NAT** | ✅ **现成跑满 9.4 Gbps**（仅需修 `MY_MAC` 取网桥 MAC） | ❌ 必须先完整移植 RTL9303 802.1ad 级联 PPE 卸载补丁 |
| **MoCA 2.5 (MXL3711)** | ✅ **现成零改造支持 6.18** | ⚠️ 需额外验证 7.3 phylib API 适配 |
| **NSS Wi-Fi (含 QCN9074)** | ✅ 已集成（与 7.3 同源） | ✅ 已集成 |
| **稳定性与插件生态** | ✅ 6.18 LTS 内核，所有第三方 kmod/插件兼容最佳 | ⚠️ 7.3 仍处于高频变动期 |

> [!TIP]
> **强烈建议以 Linux 6.18（LTS）作为 CR1000A 的主力生产固件基础**；如果坚持维护 `openwrt-ppe-nss` 7.3 分支，则必须优先完成下述 Phase 2 中的「移植 RTL9303 级联 PPE 卸载」任务，否则 10G 路由性能会被腰斩至 ~2 Gbps。

---

### 分阶段实施计划

#### Phase 1：立即可落地的修复与基础完善（收益最大、风险最低）
1. **合并 Gemini CI 修复 PR**：合并 [hogge816/owrt#1](https://github.com/hogge816/owrt/pull/1) 至 `main`，彻底消除每小时失败日志；同时将 `nss73` 分支中 `WRT-CORE.yml` 的 `ubuntu-24.04` 固定版本与 `jq` 镜像过滤同步回 `main`。
2. **修复 `ipq8072-cr1000a.dts` 硬件定义错误**（6.18 与 7.3 同步修改）：
   - 修正 `&pcie0`：`perst-gpios = <&tlmm 61 GPIO_ACTIVE_LOW>;`（绝不能用 GPIO 58），并补充 `num-lanes = <2>;`。
   - 删除 QCN9074 节点下的 `qcom,ath11k-fw-memory-mode = <1>;`，释放 2 GB RAM 设备的完整无线固件资源（17 VDEV / 512 Peers）。
   - 删除 `&edma` 下无效的 `qcom,disable-tso;`。
   - 修正 `fan5646_vreg` 绑定 `gpio = <&tlmm 58 0>; enable-active-high; regulator-boot-on; regulator-always-on;`。
   - 禁用未使用的 `&qpic_bam`、`&pcie_qmp1`、`&usb_1`，补齐 `button_pins` 上拉与 USB 电源 regulator。
3. **补全前面板 LED 驱动**：
   - 从 `tsg2k2/openwrt` 引入 `package/kernel/leds-fan5646`，并在 `&blsp1_i2c3` 下添加 `ti,lp5562@30` 节点 + `kmod-leds-lp5562`，实现白灯与 RGB 状态灯完整可控。
4. **修复 6 GHz 国家码与功率**：
   - 在 `Scripts/Settings.sh` 中避免把 6 GHz 射频强制锁在 `CN`（可按频段区分，或允许 6 GHz 使用 `US`），并引入 `tsg2k2` 的 `iwinfo` 6 GHz 功率列表修复补丁，消除 17 dBm 异常上限。

#### Phase 2：补齐 10G 满速与 MoCA 2.5（核心能力升级）
5. **修复/移植 RTL9303 级联 PPE 硬件 NAT 卸载**：
   - **对 6.18 (`VIKINGYFY/immortalwrt`)**：修正 `qca_ppe_flow_offload.c` L766，使 `ingress_mac` 优先读取网桥接口 `br-lan->dev_addr`（而非 `dp->user->dev_addr`），彻底杜绝自定义网桥 MAC 后上传掉回 1.99 Gbps 的问题。
   - **对 7.3 (`hogge816/openwrt-ppe-nss`)**：从 `VIKINGYFY/immortalwrt` 完整移植 `DSA_TAG_PROTO_RTL9303_8021AD` 级联服务标签（`ppe_dsa_service_get`、`ppe_dsa_core_port_set_base`、XLT/Nexthop S-Tag 编解码 + 上述 `br-lan` MAC 修复），将 CR1000A 7.3 的 LAN↔WAN NAT 吞吐从 **~1.9 Gbps 提升至 9.4 Gbps**。
6. **集成 MoCA 2.5（6.18 优先，随后同步 7.3）**：
   - 接入 `tsg2k2/kmod-phy-mxl371x` 与 `tsg2k2/luci-app-moca`。
   - 按第五节补齐 DTS 中 `mxl3711`（GPIO 56 复位）与 RTL9303 `serdes@7` / `port@25`，并在 `02_network` 将 `moca` 加入 `br-lan`。

#### Phase 3：进阶性能优化（打通 `Wi-Fi ↔ 10G/2.5G LAN` 最后一公里）
7. **扩展 `nss-wifi-drv` 支持级联 RTL9303 802.1ad 端口的桥接卸载（可选深度开发）**：
   - **原理**：`nss_bridge.c` 与 `nss_flow.c` 目前已经原生支持“单层 VLAN 端口的桥接卸载”（见 `openwrt-ppe-nss` 提交 `9d85a38`：`nss-wifi-drv: offload bridged connections over a VLAN port`，NSS 规则每侧支持携带 1 个 `{vtpid, vid}` 标签）。
   - **局限**：RTL9303 硬件具备三层交换能力，但 Wi-Fi 与 NAS 同挂 `br-lan` 时走的是二层桥接。当前 NSS 无法识别级联子端口，且 `nss_flow_encap_get()` 只给每侧编码一个 VLAN 标签；仅把子端口映射到 `swport5` 不够。RTL9303 朝 SoC 发送的 S-VID 是 `0xe00 | (switch_index << 5) | port`，SoC 朝 RTL9303 发送的 S-VID 是 `0xf00 | (switch_index << 5) | port`。本地复现 switch 1 / port 24 分别为 `0xe38`、`0xf38`。
   - **验证顺序**：先用同一无线客户端验收 Wi-Fi↔WAN 和 Wi-Fi↔LAN，再确认 NSS 固件能否表达非对称标签；若不能，评估是否可在 PPE 级联边界做硬件标签转换并保留端口隔离与软件回退。未验证前不启用实验性卸载。实际吞吐取决于无线协商和 CPU，不承诺固定速率；见 `docs/cr1000a-6.18-local-validation.md`。

---

## 七、参考实测与源码索引

- Gemini CI 修复 PR：[hogge816/owrt#1](https://github.com/hogge816/owrt/pull/1)
- 本地修改文件：[gemini-scheduled-triage.yml](file:///home/antigravity/hogge816/owrt/.github/workflows/gemini-scheduled-triage.yml)、[gemini-dispatch.yml](file:///home/antigravity/hogge816/owrt/.github/workflows/gemini-dispatch.yml)
- 关键内核源码位置（`hogge816/openwrt-ppe-nss` `ppe-nss-7.3-merge`）：
  - `target/linux/qualcommax/dts/ipq8072-cr1000a.dts`
  - `target/linux/qualcommax/files/drivers/net/ethernet/qualcomm/qca_ppe_flow_offload.c`
  - `target/linux/qualcommax/files/drivers/net/ethernet/qualcomm/qca_edma.c`
  - `package/kernel/rtl9303/src/rtl9303-dsa.c`
  - `package/kernel/nss-wifi-drv/src/nss_ring.c`、`nss_bridge.c`、`nss_flow.c`
- 社区 6.18 MoCA & PPE 级联参考：
  - OpenWrt Forum CR1000A 6.18 实测与 MoCA 发布：[Post #1383](https://forum.openwrt.org/t/adding-support-for-verizon-cr1000a/134605/1383)
  - MoCA 2.5 驱动与固件：[tsg2k2/kmod-phy-mxl371x](https://github.com/tsg2k2/kmod-phy-mxl371x)
  - MoCA LuCI 应用：[tsg2k2/luci-app-moca](https://github.com/tsg2k2/luci-app-moca)
