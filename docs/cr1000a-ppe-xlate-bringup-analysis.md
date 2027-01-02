# CR1000A Stage 2（`ppe-xlate` / PR #28166）启动与连通性排查记录

> 状态：**诊断固件已启动并取得实机日志；2.5G LAN 根因已定位并修复（待新固件验证）**  
> 更新时间：2027-01-01  
> 工作分支：`cr1000a-ppe-xlate`（当前 `HEAD`：`0972408`）  
> 稳定基线：`main`（`8eb453e`，**全程未修改**，可随时通过 WPS/Mesh 键进 `p30` 恢复）

---

## 1. 构建与测试基线

| 轮次 | GitHub Actions Run | 分支提交 | `openwrt-ppe-nss` 基线 | 结果 | 备注 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 构建 0 | `52973502221` | `bef5329` | `b7da1285af`（Linux `6.18.71`） | 失败 | `753` 补丁在 `generic/hack-6.18/` 早于 `qualcommax/0955` 应用，在 `33b4a61` 移至 `0990..0992` 修复 |
| 首版（Test 1） | `52981193559` | `33b4a61` | `b7da1285af`（Linux `6.18.71`） | 构建成功，实机失败 | `sysupgrade.bin` SHA-256：`bd23fb013a7f28781ad44d6ff2fee5bf551ea24a3c7ac09e47d6a371a6783c58` |
| 第二版（Test 2） | `53052079811` | `e0b7158` | `b7da1285af`（Linux `6.18.71`） | 构建成功，实机仍异常 | `sysupgrade.bin` SHA-256：`4eab5e0f73d2a74b06f128f449e8067f1caa2eb8413dae75902ee508c53af1d8` |

参考资产与基准哈希：
- `VIKINGYFY/immortalwrt`（`owrt`）：`f6c4d786b6dc95778508d980d699f19ce7f6c995`
- `board-verizon_cr1000a.ipq8074` SHA-256：`c40769139704258cb479d55b11f614ca92f85854267efb0fca29b988ed1463f8`
- `board-verizon_cr1000a.qcn9074` SHA-256：`2524b50e34fbc8666b4127ac6c0931dbebb3966d45f6f9ec14cc1bdc17198382`
- 可用 `main` 对照版本：`CR1000A-6.18-WIFI-YES-VIKINGYFY-owrt-26.12.31-11.32.56`（Linux `6.18.68`）

关键分区与恢复环境（来自前期实机 `gdisk` 与 `fw_printenv` 核查）：
- `p14`：`0:APPSBLENV`（包含 `baseMAC=78:67:0E:AF:CA:4E`，U-Boot `bootdelay=3`）
- `p20`：`rootfs`（`150.1 MiB`）
- `p24`：`rootfs_data`（`128.0 MiB`）
- `p27`：`oops`（`2.0 MiB`，sectors `1111374..1115469`）
- `p30`：`recovery`（`32 MiB`，WPS/Mesh 按键恢复，**实测可用**）

---

## 2. 两轮实机测试现象对比

| 观察项 | 首版（Run `52981193559`） | 第二版（Run `53052079811`） |
| :--- | :--- | :--- |
| 机身 LED | 当时未留意 | 闪烁 |
| Wi-Fi（`CR1000A-PPE-TEST`） | 无 | 无 |
| 10G LAN（`lan1` / `AQR113C`） | 无法协商 | 接下级路由能显示 **2.5G**，口灯亮，但 **无 IP**，且 **约每 1–2 秒重启/抖动** |
| 2.5G LAN（`lan2`/`lan3` / `RTL8221B`/`RTL8226B`） | 未连接 | 接 1G 终端显示 **未连接** |
| 管理 IP 测试 | 未连通 | 已使用默认 `192.168.10.1` 测试，不通 |
| Mesh 恢复（`p30`） | 可用 | 可用 |

> 重要修正记录：之前一轮曾误将第二版现象当作首版结果判断；用户核对后明确以上为第二版（`53052079811`）实测结果，而首版（`52981193559`）连 10G LAN 都无法协商。

---

## 3. 已确认根因与修复（Run 1 → Run 2，`e0b7158`）

通过直接解包对比 `main` 可用固件与首版 `52981193559` 固件（解压内核 + SquashFS + 反编译 DTB）确认了两个 100% 实证的构建/配置缺陷：

### 3.1 根因 1：缺失 `CONFIG_BLOCK_NOTIFIERS=y` 与 `CONFIG_NVMEM_BLOCK=y`
- **证据**：
  - `openwrt-ppe-nss` (`b7da1285af`) 的 `target/linux/qualcommax/ipq807x/config-default` 未包含 `CONFIG_BLOCK_NOTIFIERS=y` 与 `CONFIG_NVMEM_BLOCK=y`（`generic/config-6.18` 亦为 `# CONFIG_BLOCK_NOTIFIERS is not set`）。
  - 解压内核检索 `blk_nvmem`：`main` 内核为 `True`，首版 `52981193559` 为 `False`。
- **代码路径**：
  - `ipq8072-cr1000a.dts` 中 `swport5`（`lan-cpu`）与 `swport6`（`wan`）均通过 `nvmem-cells = <&base_mac ...>` 引用 `mmc@7824900` 下的 `0:APPSBLENV` 分区（`u-boot,env`）。
  - 缺少 `drivers/nvmem/block.c` 时 `of_nvmem_cell_get()` → `__nvmem_device_get()` 返回 `-EPROBE_DEFER`。
  - `ppe_v1/ppe_port.c` 的 `ppe_port_add()`（L721-L723）与 `ppe_ports_init()`（L856-L859）遇到 `-EPROBE_DEFER` 会直接中断并回滚所有端口，导致 `swport5`、`swport6` 以及依赖 `swport5` 的 `rtl9303`（`lan1/lan2/lan3`）均无法注册。
- **修复**：在 [001-kernel-rtl9303-dsa-and-nvmem.patch](../Patches/CR1000A-PPE-XLATE/001-kernel-rtl9303-dsa-and-nvmem.patch) 补回 `CONFIG_BLOCK_NOTIFIERS=y` 与 `CONFIG_NVMEM_BLOCK=y` 至 `target/linux/qualcommax/ipq807x/config-default`。

### 3.2 根因 2：`ipq-wifi` BDF 误置于 `files/` 而被忽略
- **证据**：
  - OpenWrt 的 `include/package-defaults.mk` 中 `Build/Prepare/Default` 只执行 `[ ! -d ./src/ ] || $(CP) ./src/. $(PKG_BUILD_DIR)`，忽略 `./files/`（`ipq-wifi/Makefile` 注释已过时）。
  - 首版 SquashFS 中 `lib/apk/packages/ipq-wifi-verizon_cr1000a.list` 为 **0 字节**；`/lib/firmware/ath11k/IPQ8074/hw2.0/board-2.bin` 完全缺失（仅存通用 `IPQ8074/board-2.bin`，SHA-256 `a79a1227...`），`/lib/firmware/ath11k/QCN9074/hw1.0/board-2.bin` 也只是通用版（`dbf0ca14...`）。
  - 旧 `collect` 脚本只检查 `unsquashfs -cat ... .list > /dev/null`，放过了空文件。
- **修复**：
  - [CR1000A-PPE-XLATE.sh](../Scripts/CR1000A-PPE-XLATE.sh)：改将 `board-verizon_cr1000a.{ipq8074,qcn9074}` 复制到 `package/firmware/ipq-wifi/src/`；在 `collect` 新增硬性断言（`.list` 含两路路径、两份 `board-2.bin` SHA-256 精确校验、解压 FIT 内核必须包含 `blk_nvmem`）。
  - [test_cr1000a_ppe_xlate.py](../Tests/test_cr1000a_ppe_xlate.py)：增加源码不变量断言（检查 `CONFIG_BLOCK_NOTIFIERS=y`、`CONFIG_NVMEM_BLOCK=y` 与 `ipq-wifi/src/` 路径）。

---

## 4. 第二版（Run `53052079811`）离线深度核查已排除项

已下载并解包 Run `53052079811` 产物（`/tmp/stage2-diag/run2*`）逐项验证：

### 4.1 产物与镜像封装
- `source.txt` 确认：`openwrt=b7da1285af89c7a4f7d7938a35a5ebb999888646`、`builder=e0b715837845f7bb9d9c772bdd99418516a8817e`、`kernel=6.18.71`、`moca=false`。
- `ipq-wifi-verizon_cr1000a.list` 已正确包含两路 `board-2.bin`，SquashFS 内两份文件 SHA-256 与预期完全一致：
  - `lib/firmware/ath11k/IPQ8074/hw2.0/board-2.bin`：`c40769139704258cb479d55b11f614ca92f85854267efb0fca29b988ed1463f8`
  - `lib/firmware/ath11k/QCN9074/hw1.0/board-2.bin`：`2524b50e34fbc8666b4127ac6c0931dbebb3966d45f6f9ec14cc1bdc17198382`
- SquashFS 为 `xz` 压缩、256 KiB 块大小（约 `10.43 MiB`），与 `main` 格式一致；FIT `Load/Entry` 均为 `0x41000000`，默认配置 `config@verizon_cr1000a`，与 `main` 一致。
- `CONTROL` 含 `BOARD=verizon_cr1000a`；`run1.dtb` 与 `run2.dtb` 二进制完全一致。

### 4.2 内核符号与驱动字符串对比（Run 2 vs `main`）

| 字符串/标识 | Run 2 (`6.18.71`) | `main` (`6.18.68`) | 说明 |
| :--- | :---: | :---: | :--- |
| `blk_nvmem` / `blk_register_notify` / `of_put_partition` / `mmc_blk_alloc` | True | True | eMMC GPT 分区 NVMEM 链路已编译 |
| `u-boot,env` / `mac-base` / `nvmem_layout_parse_mac_base` | True | True | `0:APPSBLENV` ASCII `baseMAC` 解码已编译 |
| `qcom,ipq8074-ppe` / `ppe_ports_wait` / `ppe_ports_init` / `ppe_l2_dsa_end` | True | False | `ppe_v1` 与 `003` 级联补丁已编译 |
| `qcom,ipq8074-uniphy` / `uniphy_probe` / `uniphy_lane_set_mode` | True | False | `pcs-qcom-uniphy` 已编译 |
| `qcom,ipq8074-cpr4` / `cpr4_` | True | False | CPRv4 电源域驱动已编译（取代 `main` 的 CPR3/CPR4） |
| `qcom,spi-qup` / `qcom,bam-v1.7.0` / `qcom,ipq4019-mdio` / `qcom,sdhci-msm-v4` | True | True | 核心总线控制器已编译 |
| `qcom,gcc-ipq8074` / `qcom,ipq8074-cmn-pll` / `qcom,ipq8074-pinctrl` / `qcom,pmp8074` / `qcom,spmi-pmic-arb` | True | True | 时钟/PMIC/GPIO 控制器已编译 |
| `qcom,pcie-ipq8074-gen3` / `wcss-sec-pil` / `qcom,ipq8074-wcss` | True | True | PCIe0 与无线子系统 remoteproc 已编译 |
| `qcom,kpss-wdt` / `qcom,ipq8074-tsens` / `thermal-zones` | True | True | 看门狗与温控已编译 |
| `squashfs` / `overlay` / `xz_dec` / `zstd` / `ext4` / `mmcblk` | True | True | 根文件系统链完整 |
| `dsa_register_switch` / `dsa_tag_drivers_register` / `aquantia` | True | True | DSA 核心与 Aquantia PHY（内置）已编译 |
| `CONFIG_PSTORE` / `CONFIG_PSTORE_RAM` | **False**（`generic/config-6.18` 未开） | `main` DTS 有 `ramoops@4f200000` | **目前无 `ramoops` 崩溃日志留存** |
| `leds-fan5646` | False | False | 两版均未内置顶灯驱动 |

### 4.3 内核模块、DTS 与用户态配置
- `lib/modules/6.18.71/` 中 `tag_rtl9303_8021ad.ko`、`rtl9303-spi.ko`、`rtl9303-mdio.ko`、`rtl9303-mdio-serdes.ko`、`rtl9303-pcs.ko`、`rtl9303-dsa.ko`、`realtek.ko`、`ath11k.ko`、`ath11k_ahb.ko`、`ath11k_pci.ko` 均存在，`vermagic=6.18.71 SMP mod_unload aarch64` 一致；`etc/modules-boot.d/` 含 `18-phy-aquantia`、`18-phy-realtek`、`49-dsa-rtl9303-tag`、`50-dsa-rtl9303-spi`。
- 全量归一化对比 `main.dts` 与 `run2.dts` 的 `spi@78b9000` 节点：结构完全一致（仅去掉 `moca=false` 对应的 `serdes@7` 与 `port@19`）。
- 解析 `run2.dts` 内所有关键 phandle：
  - `swport5` → `baseMAC` cell `1`、`uniphy1` (`pcs@7a10000`) channel `0`、`10gbase-r` `fixed-link 10000`
  - `swport6` → `baseMAC` cell `0`、`uniphy2` (`pcs@7a20000`) channel `0`、`usxgmii` `in-band-status`
  - `rtl9303` `port@1b` → `ethernet = swport5`、`serdes@9`
  - `lan1` (`port@8`) → `mdio-bus@2/ethernet-phy@0`、`serdes@3`
  - `lan2` (`port@14`) → `mdio-bus@0/ethernet-phy@7`、`serdes@5`
  - `lan3` (`port@18`) → `mdio-bus@1/ethernet-phy@3`、`serdes@6`
- `etc/board.d/02_network`：`verizon,cr1000a` 配置 `lan1 lan2 lan3` / `wan`；`bin/config_generate` 默认 `lan` IP 为 `192.168.10.1`。
- `11-ath11k-caldata`、`11_fix_wifi_mac`、`lib/wifi/mac80211.uc`（`2.4G/5G` 开启、`6G` 关闭、SSID `CR1000A-PPE-TEST`、密钥 `12345678`）、`etc/uci-defaults/12-cr1000a-defaults` 静态审阅均未发现语法错误。
- `manifest` 含 `netifd`、`dnsmasq`、`firewall4`、`procd`、`uhttpd`、`luci`、`wpad-basic-mbedtls`（`wpad-openssl` 为 `=m`）、`cr1000a-recovery`、`uboot-envtools`。
- 静态审阅 `001`（`0990..0992` + `809-03/04`）、`003`（`ppe_l2`/`ppe_flow`/`ppe_switchdev`/`ppe_edma_rx`）、`ppe_soc.c`（`ppe_ipq8074_mux`）、`ppe_port.c`、`ppe_test_port.c`（`p == 5 && speed >= 2500` 置 `PPE_XGMAC_USXGMII` 为作者单测明确预期）、`pcs-qcom-uniphy.c`、`rtl9303-dsa.c`、`rtl9303-mdio.c`、`rtl9303-spi.c` 均未发现显性的编译/ABI/空指针错误。

### 4.4 `main` 与 Run 2 之间仍存在的内核/补丁差异（潜在变量）
1. **电源/时钟框架不同**：`openwrt-ppe-nss` 使用新版 `qcom,ipq8074-cpr4`（`0120..0126`）+ NPU rail（`0173..0177`）+ 新 `efuse@a4000` cell 定义 + `0147` GCC 直接引用 UNIPHY 时钟。
2. **保留内存布局不同**：`main` 为 `q6@4b000000`（`0x4000000`）+ `q6_etr@4f000000` + `m3_dump@4f100000` + `ramoops@4f200000`；Run 2 为 `wcnss@4b000000`（`0x5f00000`）+ `q6_etr_dump@50f00000` + `m3_dump@51000000`（**空闲起始地址为 `0x51100000`**，若将 `ramoops` 放在 `0x4f200000` 会与 `wcnss` 冲突）。
3. **无线栈差异**：`openwrt-ppe-nss` 移除了 `qcom,ath11k-fw-memory-mode = <1>`（CR1000A 为 2 GB RAM，通常非内存不足），并带 `ath11k`  Ethernet 默认模式与直交 `ppe_v1` 的 `0981..0988` 补丁；同时 Run 2 默认装入 `wpad-basic-mbedtls`（支持 `psk2`，`wpad-openssl` 为 `=m`）。
4. **未移植的 `VIKINGYFY` 补丁**：`722/723/725/726`（Aquantia USXGMII/协议配置，因 `jb` 的 `ipq8072-haze` 未带这些补丁）、`754/756/757`（DSA/bridge 多树 FDB/VID 保护）、`805`（U-Boot env CRC 损坏时 defer）、`0193`（crypto 时钟）。
5. **`003` 运行时路径尚未被实机覆盖**：虽然 `ppe_l2_dsa_end()` 仅在流卸载时调用，但 `ppe_l2_dsa_apply()` 会在 `ppe_l2_apply()` 每次执行时运行（未分配槽位时 `d->rule < 0` 直接跳过）。

---

## 5. Run 2 异常现象的待验证假设（**均未证实，需日志定案**）

结合“**无 Wi-Fi + 10G LAN 2.5G 约每 1–2 秒重启/抖动且无 IP + 1G 终端接 2.5G LAN 未连接 + 机身灯闪烁 + Mesh 可恢复**”：

> 关键时间约束：设备 `0:APPSBLENV` 中 `bootdelay=3`，且 DTS `chosen` 含 `bootargs-append = " panic=10"`。一次经由 U-Boot 的完整 `panic=10` 重启至少需要 **15–25 秒**，因此真正的 **1–2 秒周期**通常不是常规 `panic=10` 经过 U-Boot 的重启循环（除非实际发生的是无延时硬件复位/看门狗，或“1–2 秒重启”指的是端口/PHY 链路闪断）。

- **假设 H1（内核运行中，但 `rtl9303` / `aqr113c` / `phylink` / `netifd` 异常导致 `lan1` 1–2 秒抖动，`lan2`/`lan3` 未唤醒，同时 `ath11k` 独立失败）**：
  - 例如 `aqr113c` 在缺乏 `723/726` 时系统侧 USXGMII 不稳，或 `rtl9303` SPI/MDIO/PCS 通信异常，或 `ppe_v1` `swport5` 与 `rtl9303` `port@1b` 链路抖动；若同时 `ath11k` 因 `0130` WCSS/`0981..0988` Ethernet 模式或 `wpad` 报错，则会表现为无 Wi-Fi + 无 IP。
- **假设 H2（早期内核或驱动发生未走 `panic=10` 的硬件复位/看门狗/SError/CPRv4 电压异常）**：
  - 需核查 `qcom,ipq8074-cpr4`、`0177` NPU rail、`uniphy` 复位与 `gcc-ipq8074` 在 CR1000A（IPQ8072）上的实际表现。
  - 若每次重启实际都在 `init` 前崩溃，则 Wi-Fi 和 `lan2`/`lan3` 永远不会启动，`lan1`（AQR113C 片上固件）在短暂上电/复位期间可能反复与下级路由协商出 2.5G 并熄灭。
- **假设 H3（`ppe_v1` `ppe_probe()` 在 Run 2 中依然未完成，例如 `0:APPSBLENV` 虽编译进 `blk_nvmem` 但运行期仍失败或卡在 `ppe_ports_wait()`/`ppe_hw_init()`）**：
  - 需通过 `dmesg` 直接核实 `qcom-ppe-v1`、`blk_nvmem`、`u-boot-env`、`rtl9303`、`ath11k` 的实际探测日志。

---

## 6. 下一步方案：免拆机（无 TTL）日志取证

由于设备无串口且第二版无任何网络连通性，**不再盲改猜编**，改为在 `cr1000a-ppe-xlate` 编一版**临时诊断固件**（全程不动 `main` 与 `p30` 恢复分区）：

1. **用户态启动日志实时落盘（非破坏性）**：
   - 在早期 `init`（不依赖网络）每 2–5 秒将以下内容追加写入 `/overlay`（`rootfs_data`）或 `tmpfs` + 持久化文件并 `sync`：
     - `dmesg`（重点关注 `blk_nvmem`、`u-boot-env`、`cpr4`、`uniphy`、`qcom-ppe-v1`、`rtl9303`、`aquantia`、`realtek`、`ath11k`、`wcss`、`Oops/WARNING`）
     - `ip -br link`、`ip addr`、`cat /proc/net/dev`、`lsmod`、`iw dev`
     - `cat /sys/kernel/debug/qcom-ppe/*`（若 `qcom-ppe` 已注册）
     - `cat /tmp/log/*` / `logread`
2. **内核崩溃/挂载前日志留存（待用户确认二选一）**：
   - **选项 A（不碰 `p27`）**：先只写 `rootfs_data`（`/root/stage2-boot.log`），刷入等待 30–60 秒后 Mesh 恢复进 `main`，挂载 `rootfs_data` 读取。*局限：若崩在挂载 `rootfs_data` 之前，该文件将为空。*
   - **选项 B（推荐，连挂载前崩溃也能抓）**：在临时诊断版启用 `CONFIG_PSTORE=y`、`CONFIG_PSTORE_RAM=y`、`CONFIG_PSTORE_CONSOLE=y` 并将 `ramoops` 预留在 **`0x51100000`（`0x100000`）**（严格避开 `wcnss@4b000000..0x50f00000` 与 `m3_dump@51000000`；注意 `main` 默认 `ramoops` 在 `0x4f200000`，跨系统回读 `0x51100000` 需在 `main` 里手动读取或由 `ppe-xlate` 自身启动时转存），**或者**在用户明确授权并先备份原内容后，将 `pstore_blk` / 早期 `dmesg` 原始流写入 `2 MiB` `/dev/mmcblk0p27`（`oops` 分区），回 `main` 后直接读取即可定位到最后一行内核输出（掉电也不丢）。

拿到真实 `dmesg` 后即可一次确认根因（CPRv4 / `ppe_v1` / `uniphy1` / `rtl9303` / `blk_nvmem` / `ath11k`），再做针对性修复并移除临时诊断代码。

### 6.1 方案 B 落实记录（2027-01-01）

- **`oops` 分区备份（已完成）**：`backups/cr1000a-oops-p27-20270101.bin`（`2 MiB`，`p27` 全量），SHA-256 `4bda3a28f4ffe603c0ec1258c0034d65a1a0d35ab7bd523a834608adabf03cc5`（与实机 `dd` 复核一致）；内容为全 `0xff`，确认原分区为空。备份文件与校验和未纳入 Git 跟踪。
- **诊断补丁**：[005-stage2-diagnostic-pstore-bootlog.patch](../Patches/CR1000A-PPE-XLATE/005-stage2-diagnostic-pstore-bootlog.patch)，由 `CR1000A-PPE-XLATE.sh apply` 依次应用：
  1. `ipq807x/config-default` 启用 `CONFIG_PSTORE=y`、`CONFIG_PSTORE_CONSOLE=y`、`CONFIG_PSTORE_BLK=y`，后端固定为 `/dev/mmcblk0p27`（`kmsg_size=256 KiB`、`console_size=128 KiB`、`max_reason=2`，关闭压缩便于离线解析），并关闭 `CONFIG_PANIC_ON_OOPS` 使 oops 后系统继续运行、由 pstore 延迟工作队列把 oops 记录刷入 `p27`。
  2. `ipq8072-cr1000a.dts` 的 `bootargs-append` 追加 `pstore_blk.best_effort=1 pstore_blk.blkdev=/dev/mmcblk0p27 ...`。
  3. 内核补丁 `0993-pstore-blk-wait-for-block-device.patch`：`late_initcall` 阶段等待 `early_lookup_bdev()` 解析到 `mmcblk0p27`（最多 10 秒），避免 eMMC 分区异步扫描尚未完成导致 `pstore_blk` 注册失败。
  4. 新增 procd 服务 `stage2-diag`（`START=11`）与 `/usr/share/stage2-diag.sh`：每 2 秒将 `dmesg`、`ip -br link`/`ip addr`、`/proc/net/dev`、`lsmod`、`iw dev`、`/sys/kernel/debug/qcom-ppe/*`、`logread` 原子覆盖写入 `/root/stage2-diag.{dmesg,net}`，并向 `/root/stage2-diag.log` 追加带 `boot_id`/`uptime` 的心跳行；启动时把 `/sys/fs/pstore/*` 归档到 `/root/stage2-pstore/`。
- **构建产物（2027-01-01）**：GitHub Actions Run `53089870431` 成功，提交 `0972408`；`output/CR1000A-PPE-XLATE-53089870431/openwrt-qualcommax-ipq807x-verizon_cr1000a-squashfs-sysupgrade.bin`，SHA-256 `1773ffe600ab191a4c6c6a9d83f3d1db45c82e06b4c3532d9b9c17c49b1a66e0`；已核实 DTB `bootargs-append` 含 pstore 参数、内核含 `pstore_blk`/`pstore_console` 符号且未编译 `mtdpstore`、rootfs 已启用 `S11stage2-diag`。
- **刷入后取证**：等待 30–60 秒，若仍未恢复网络则用 Mesh/WPS 键进 `p30` 恢复 `main`，通过 SSH 读取 `/root/stage2-diag.log`、`/root/stage2-diag.dmesg`、`/root/stage2-diag.net`、`/root/stage2-pstore/`；若挂载前已复位，则从 `main` 用 `dd if=/dev/mmcblk0p27` 回读 pstore 原始流离线解析。

---

## 7. 临时诊断产物与排查命令索引

本地已保留用于继续排查的解包目录（勿提交到 Git，待 Stage 2 硬件正常启动后清理）：
- `/tmp/stage2-diag/CR1000A-PPE-XLATE-52981193559/`、`extracted/`、`cr1000a.dts`、`k.gz`（Run 1）
- `/tmp/stage2-diag/run2/`、`run2-ext/`、`run2.dts`、`run2-k.gz`、`run2.dtb`（Run 2）
- `/tmp/stage2-diag/main-rel/`、`main-extracted/`、`main.dts`、`mk.gz`（`main` 对照）
- `/tmp/stage2-ref/jb/`（`openwrt-ppe-nss@b7da1285af`）、`/tmp/stage2-ref/vf/`（`VIKINGYFY/immortalwrt@f6c4d786b6`）

---

## 8. 诊断固件（Run `53089870431`）实机日志结论与修复（2027-01-01）

### 8.1 实机现象（用户反馈 + 串口/系统日志）

- 系统可启动，Wi-Fi 可用（`phy0` 5G 完成 60s DFS CAC 后 `AP-ENABLED`，PC `10:0b:a9:7d:a6:b8` 关联并获取 `192.168.10.239`；`phy1` 2.4G 也有客户端尝试关联，但部分 STA 反复 `AP-STA-POSSIBLE-PSK-MISMATCH`）。
- 10G LAN（`lan1`，AQR113C）与 WAN（`wan`，AQR113C）链路均 Up（协商 2.5Gbps），有数据流量。
- 2.5G LAN（`lan2`/`lan3`，RTL8221B）在 LuCI/状态中显示**未连接**，且 `netifd` 日志中完全没有 `lan2`/`lan3` 设备。

### 8.2 关键日志：`rtl9303_spi` 加载期间内核 Oops

```text
[   11.588721] rtl9303-dsa rtl9303-dsa.1.auto lan1 (uninitialized): PHY [...mdio-controller-2:00] driver [Aquantia AQR113C] (irq=POLL)
[   11.762285] Unable to handle kernel access to user memory outside uaccess routines at virtual address 0000000000000000
...
pc : rtl826x_config_aneg+0x198/0x260 [realtek]
lr : rtl826x_config_aneg+0x180/0x260 [realtek]
Call trace:
 rtl826x_config_aneg+0x198/0x260 [realtek]
 rtl822xb_config_init+0x10/0xc0 [realtek]
 phy_init_hw+0x64/0xa0
 phy_attach_direct+0x18c/0x388
 phylink_fwnode_phy_connect+0x138/0x1b8
 phylink_of_phy_connect+0x18/0x20
 dsa_user_create+0x214/0x414
 dsa_port_setup+0xa8/0x148
 dsa_register_switch+0xb70/0xe10
 rtl9303_dsa_probe+0x1d4/0x2c0 [rtl9303_dsa]
 ...
 rtl9303_spi_probe+0x154/0x1a0 [rtl9303_spi]
```

- 反汇编 Run `53089870431` 的 `realtek.ko` 确认：kallsyms 将地址 `0x2ec0` 的匿名函数归入 `rtl826x_config_aneg` 符号范围，该函数实际是 `rtl822x_set_serdes_option_mode()`；崩溃指令为 `ldrb w0, [x0]`，`x0` 来自 `ldr x0, [x19, #1192]`（`phydev->priv`），即 `rtl822x_init_phycr1()` 内联后解引用 `priv->enable_aldps` 时 `priv == NULL`。

### 8.3 根因：三个 RTL822x 驱动表项缺少 `.probe = rtl822x_probe`

- OpenWrt 的 `720-04-net-phy-realtek-setup-aldps.patch` 新增 `struct rtl822x_priv`，仅在 `rtl822x_probe()` 中分配并赋值给 `phydev->priv`，随后 `rtl822x_init_phycr1()` 无条件解引用 `priv->enable_aldps`。
- 但在 `openwrt-ppe-nss` 基线（Linux `6.18.71` + 现有 realtek 补丁）的 `realtek_drvs[]` 中，以下三个表项的 `.config_init` 指向 `rtl822x_config_init`/`rtl822xb_config_init`，却**没有设置 `.probe`**：
  - `RTL8226B_RTL8221B 2.5Gbps PHY`（`rtl8221b_match_phy_device`）
  - `RTL8226-CG 2.5Gbps PHY`（`0x001cc838`）
  - `RTL8226B-CG_RTL8221B-CG 2.5Gbps PHY`（`0x001cc848`）
- CR1000A 的 `lan2`/`lan3` PHY（RTL8221B）命中上述表项，`phydev->priv` 保持 `NULL`；`dsa_register_switch` 在创建 `lan2` 的 `dsa_user_create → phy_attach_direct → phy_init_hw → config_init` 时 Oops，杀死 `kmodloader` 并中断 DSA 注册。
- 由于 `lan1`（port@8）在 `lan2`（port@20）之前已完成创建，`lan1` 的 netdev 得以保留并正常工作；`lan2`/`lan3` 则未创建，因此表现为“10G LAN + WAN 正常、2.5G 未连接”。

### 8.4 修复

1. 新增 [006-net-phy-realtek-add-missing-probe.patch](../Patches/CR1000A-PPE-XLATE/006-net-phy-realtek-add-missing-probe.patch)，在 OpenWrt 源码树中新增 `target/linux/generic/pending-6.18/720-09-net-phy-realtek-add-missing-probe-for-rtl822x.patch`，为上述三个表项补上 `.probe = rtl822x_probe`。已由 [CR1000A-PPE-XLATE.sh](../Scripts/CR1000A-PPE-XLATE.sh) 的 `apply` 流程自动应用，并在 [test_cr1000a_ppe_xlate.py](../Tests/test_cr1000a_ppe_xlate.py) 增加不变量断言。
2. 附带修复 overlay 不持久：日志显示 `mount_root` 因 `mkfs.f2fs: not found` 无法格式化 overlay，最终退回 tmpfs（`/root/stage2-diag.*` 等重启即丢）。对照 `main` 固件 manifest，`openwrt-ppe-nss` 默认配置缺少 `kmod-fs-f2fs`/`f2fs-tools`/`mkf2fs`；已在 [CR1000A-PPE-XLATE-WIFI-YES.txt](../Config/CR1000A-PPE-XLATE-WIFI-YES.txt) 补入这三个包。

### 8.5 其余日志观察（非本次根因）

- `pstore_zone: move zone from 0 to 1 failed / recover failed`：仅诊断补丁 `005` 的 pstore_blk 行为，不影响正常功能，待 2.5G 验证通过后移除 `005`。
- `phy1`（2.4G）部分客户端 `AP-STA-POSSIBLE-PSK-MISMATCH`：5G 同一 AP 配置可正常完成 4 次握手，优先排查客户端保存的旧密钥/加密方式。
- WAN `udhcpc` 日志中仅见 `broadcasting discover`，未见 `DHCPOFFER`/租约；若上游确为 DHCP，需要结合完整日志确认是否后续获得地址，或检查 WAN 口对接设备要求。
- `thermal thermal_zone*: Failed to set trips: -34`、`br-lan: failed to start userspace STP` 为既有告警，暂不影响连通性。

### 8.6 下一步验证

1. 使用 `006` + 新增 f2fs 包重新构建并刷入，确认 `dmesg` 无 `realtek` Oops，`ip link`/LuCI 出现 `lan2`/`lan3` 且 2.5G 链路 Up、可正常收发。
2. 确认 `/overlay` 挂载成功（`mount | grep overlay` 为 f2fs 而非 tmpfs）。
3. 验证通过后移除临时诊断补丁 `005` 及 `stage2-diag` 服务，再评估 WAN DHCP 与 2.4G Wi-Fi 客户端问题。

---

## 9. 实机验证：Stage 2 基线 + 9303 桥域 TX VID（2027-01-02）

> 测试对象：`192.168.2.1`（CR1000A，`verizon,cr1000a`，Linux `6.18.71 #0 SMP Wed Dec 30 23:44:20 2026`，`OpenWrt SNAPSHOT r0-b7da128`）。
> 本次只验证 **Stage 2 基线**（`006` 修复 + `f2fs` overlay + `005` 诊断）以及 **`007` 桥域 TX VID 阶段一**，不涉及 Wi-Fi↔LAN 二层卸载（阶段二/后续补丁）。

### 9.1 固件启动与基线检查

- 固件刷写后正常启动（`boot=a83ce00e`，启动时间 2027-01-01 23:57），`/overlay` 已切换为 **f2fs**（`mount_root: switching to f2fs overlay`），无 `mkfs.f2fs: not found` 回退 tmpfs。
- `dmesg`/pstore **无 `realtek` Oops**，`lan1`/`lan2`/`lan3` 全部创建并加入 `br-lan`：
  - `lan1`（AQR113C）链路 `2.5Gbps/Full`；
  - `lan2`（RTL8226B-CG_RTL8221B-CG）`1Gbps/Full`；
  - `lan3`（RTL8226B-CG_RTL8221B-CG）`1Gbps/Full`。
- `lan-cpu`（PPE port 5）`10Gbps/Full` Up；`pppoe-wan` 正常拨号并获取 IPv4（`100.118.16.56`）与 IPv6。
- Wi-Fi 双频 `phy0`（5G）与 `phy1`（2.4G）均正常启用（SSID `PDCN`/`PDCN_5G`）。
- 日志中仍有既有告警（`thermal ... Failed to set trips: -34`、`br-lan: failed to start userspace STP`、`pstore_zone recover failed`），不影响连通性。

### 9.2 9303 桥域 TX VID（阶段一）验证

- `dmesg` 出现 `rtl9303-dsa rtl9303-dsa.1.auto: bridge TX VID 0xd01 for ports 0x1100100`，并在 `BR_ISOLATED` 切换时出现 `bridge TX VID 0xd01 released` / 重新下发。
- 实际桥域 VID 为 **`0xd01`**：`0xd00 | (ds->index=0 << 5) | bridge=1`，本机 `ds->index` 为 0；`0x1100100` = bit 8/20/24，正好是 `lan1(p8)`、`lan2(p20)`、`lan3(p24)` 三个用户口。VLAN 成员为这三个口 + CPU 口，用户口 egress untagged。
- **测试注入方式**：内核 6.18 的 `dsa_conduit_prechangeupper_sanity_check()` 会对 conduit 上创建 VLAN upper 返回 `-EBUSY`（`DSA conduit cannot join unknown upper interfaces`），因此设计 §6.1 的 `ip link add link swport5 ... type vlan` 在当前内核上无法执行（实测 `RTNETLINK answers: Resource busy`）。改为在路由器上用 `AF_PACKET` 直接向 `lan-cpu` 注入带 `0x88a8` S-tag 的原始帧完成测试；另外测试帧必须带有效 IPv4/ICMP 校验和，校验和为 0 时帧不会到达对端（在 `lan-cpu` tcpdump 可见但被丢弃）。
- **测试结果**（目的口 `lan2` 主机 MAC `02:00:00:16:1f:01` 抓包）：

| 阶段 | 发送内容 | `lan2` 抓包结果 | 结论 |
| :--- | :--- | :--- | :--- |
| A | `0xd01`，已知 MAC（`lan2` 主机） | 3/3 收到，出口 untagged | 已知单播定向到目标口正常 |
| B | `0xd01`，已知 MAC（`lan1` 主机 `50:84:92:3d:8a:cd`） | 0 帧 | 未泄漏到 `lan2`，按 FDB 定向 |
| C | `0xd01`，未知 MAC `02:00:00:00:00:99` | 3/3 收到 | FDB 未命中时泛洪到桥内 LAN 口 |
| D | 错误 VID `0xd02` | 0 帧 | 未配置 VID 不转发 |
| E | `bridge link set dev lan2 isolated on` 后发 `0xd01` | dmesg `bridge TX VID 0xd01 released`；0 帧 | `BR_ISOLATED` 正确触发回退 |
| F | `bridge link set dev lan2 isolated off` 后发 `0xd01` | dmesg 重新 `bridge TX VID 0xd01 for ports 0x1100100`；帧恢复到达 | 条件恢复后重新启用 |

- 测试后已删除路由器 `/tmp` 临时文件，未创建任何 VLAN 设备；`lan1/2/3` 均为 forwarding，`lan2 isolated=off`，`0xd01` 处于正常启用状态。
- **后续修正**：[cr1000a_bridge_vid_test.sh](../Scripts/cr1000a_bridge_vid_test.sh) 与设计文档 §6.1 的默认值需同步为 `--parent lan-cpu`、`--vid 3329`（`0xd01`），并改用原始帧注入（或明确仅在支持 conduit VLAN upper 的内核/环境下使用 `ip link add ... type vlan`）；`0xd21` 只适用于 `ds->index=1` 的假设。
