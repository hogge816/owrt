#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail

readonly device=CONFIG_TARGET_qualcommax_ipq807x_DEVICE_verizon_cr1000a=y
readonly repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
readonly patch_dir="$repo_dir/Patches/CR1000A-PPE-XLATE"

# Pinned VIKINGYFY/immortalwrt commit providing CR1000A out-of-tree packages & BDFs.
readonly vf_repo=https://github.com/VIKINGYFY/immortalwrt.git
readonly vf_rev=f6c4d786b6dc95778508d980d699f19ce7f6c995
readonly bdf_ipq8074_sha256=c40769139704258cb479d55b11f614ca92f85854267efb0fca29b988ed1463f8
readonly bdf_qcn9074_sha256=2524b50e34fbc8666b4127ac6c0931dbebb3966d45f6f9ec14cc1bdc17198382

# Optional MoCA stage: same pinned upstream commits as CR1000A-6.18.
readonly mxl_repo=${CR1000A_MXL_REPO:-https://github.com/tsg2k2/kmod-phy-mxl371x.git}
readonly mxl_rev=cea457325c9d0f0b3057092e32e6a084e67fec73
readonly luci_repo=${CR1000A_LUCI_MOCA_REPO:-https://github.com/tsg2k2/luci-app-moca.git}
readonly luci_rev=3e58e6f0ac7682ad7d0df5526ac52ac0ebe5bc70
readonly moca_packages=(kmod-phy-mxl371x mxl-firmware mxl-firmware-verizon-cr1000a luci-app-moca)

fail() { printf 'CR1000A-PPE-XLATE: %s\n' "$*" >&2; exit 1; }

kernel_version() {
    local point
    point=$(sed -n 's/^LINUX_VERSION-6\.18 = \(\.[0-9][0-9]*\)$/\1/p' target/linux/generic/kernel-6.18 2>/dev/null)
    [[ -n "$point" ]] || fail 'unexpected kernel point release'
    printf '6.18%s\n' "$point"
}

require_source() {
    local head
    head=$(git rev-parse HEAD) || fail 'missing OpenWrt git revision'
    if [[ -n "${WRT_SOURCE_REV:-}" && "$head" != "$WRT_SOURCE_REV" ]]; then
        fail 'unexpected OpenWrt source revision'
    fi
    grep -Fxq 'KERNEL_PATCHVER:=6.18' target/linux/qualcommax/Makefile || fail 'unexpected qualcommax kernel series'
    grep -Fxq 'CONFIG_QCOM_PPE_V1=y' target/linux/qualcommax/ipq807x/config-default || fail 'source lacks CONFIG_QCOM_PPE_V1=y'
    [[ -d target/linux/qualcommax/files/drivers/net/ethernet/qualcomm/ppe_v1 ]] || fail 'source lacks ppe_v1 driver'
    kernel_version > /dev/null
}

fetch_pinned() {
    local url=$1 rev=$2 dest=$3
    git init -q "$dest"
    git -C "$dest" fetch -q --depth 1 "$url" "$rev"
    git -C "$dest" checkout -q --detach FETCH_HEAD
    [[ "$(git -C "$dest" rev-parse HEAD)" == "$rev" ]] || fail "unexpected revision from $url"
}

import_vf_assets() {
    local work
    if [[ -n "${CR1000A_VF_DIR:-}" ]]; then
        work=$CR1000A_VF_DIR
    else
        work=$(mktemp -d)
        trap 'rm -rf -- "$work"' RETURN
        git init -q "$work"
        git -C "$work" remote add origin "$vf_repo"
        git -C "$work" fetch -q --depth 1 --filter=blob:none origin "$vf_rev"
        git -C "$work" sparse-checkout init --cone
        git -C "$work" sparse-checkout set package/kernel/rtl9303 package/viking/cr1000a-recovery package/firmware/ipq-wifi
        git -C "$work" checkout -q --detach FETCH_HEAD
        [[ "$(git -C "$work" rev-parse HEAD)" == "$vf_rev" ]] || fail 'unexpected VIKINGYFY revision'
    fi

    for p in package/kernel/rtl9303 package/viking/cr1000a-recovery; do
        [[ -s "$work/$p/Makefile" ]] || fail "missing $p in VIKINGYFY source"
        mkdir -p "$(dirname "$p")"
        rm -rf -- "$p"
        cp -r -- "$work/$p" "$p"
    done

    mkdir -p package/firmware/ipq-wifi/src
    cp -- "$work/package/firmware/ipq-wifi/src/board-verizon_cr1000a.ipq8074" package/firmware/ipq-wifi/src/
    cp -- "$work/package/firmware/ipq-wifi/src/board-verizon_cr1000a.qcn9074" package/firmware/ipq-wifi/src/
    printf '%s  package/firmware/ipq-wifi/src/board-verizon_cr1000a.ipq8074\n' "$bdf_ipq8074_sha256" | sha256sum -c -
    printf '%s  package/firmware/ipq-wifi/src/board-verizon_cr1000a.qcn9074\n' "$bdf_qcn9074_sha256" | sha256sum -c -
}

check_config() {
    local moca=${1:-false} symbol pkg
    for symbol in CONFIG_TARGET_qualcommax=y CONFIG_TARGET_qualcommax_ipq807x=y \
                  "$device" CONFIG_PACKAGE_kmod-dsa-rtl9303-spi=y \
                  CONFIG_PACKAGE_cr1000a-recovery=y CONFIG_PACKAGE_ipq-wifi-verizon_cr1000a=y \
                  CONFIG_PACKAGE_ath11k-firmware-qcn9074=y CONFIG_PACKAGE_kmod-ath11k-ahb=y \
                  CONFIG_PACKAGE_kmod-ath11k-pci=y CONFIG_PACKAGE_kmod-nft-offload=y \
                  CONFIG_PACKAGE_luci=y; do
        grep -Fxq "$symbol" .config || fail "resolved config requires $symbol"
    done
    for symbol in CONFIG_PACKAGE_kmod-nss-wifi-drv=y CONFIG_ATH11K_NSS_WIFI=y \
                  CONFIG_PACKAGE_qca-ppe-qos=y; do
        ! grep -Fxq "$symbol" .config || fail "ppe-xlate config forbids $symbol"
    done
    if [[ "$moca" == true ]]; then
        for pkg in "${moca_packages[@]}"; do
            grep -Fxq "CONFIG_PACKAGE_$pkg=y" .config || fail "MoCA build requires CONFIG_PACKAGE_$pkg=y"
        done
    fi
}

[[ $# -ge 2 ]] || fail 'usage: CR1000A-PPE-XLATE.sh <apply|moca|config|collect> <source-dir> [args]'
action=$1
cd -- "$2"
case "$action" in
    apply)
        require_source
        import_vf_assets
        for p in 001-kernel-rtl9303-dsa-and-nvmem \
                 002-cr1000a-board-dts-and-glue \
                 003-ppe-v1-rtl9303-cascade-and-rx-order \
                 004-cr1000a-wifi-and-boot-defaults \
                 005-stage2-diagnostic-pstore-bootlog \
                 006-net-phy-realtek-add-missing-probe \
                 007-rtl9303-bridge-domain-tx-vid \
                 008-ppe-xgmac-gpsl-max-frame \
                 009-ppe-rtl9303-bridge-aggregation; do
            git apply --check "$patch_dir/$p.patch"
            git apply "$patch_dir/$p.patch"
        done
        if [[ -n "${WRT_SSID:-}" ]]; then
            sed -i "s/ssid='.*'/ssid='${WRT_SSID}'/g" package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc
        fi
        if [[ -n "${WRT_WORD:-}" ]]; then
            sed -i "s/key='.*'/key='${WRT_WORD}'/g" package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc
        fi
        python3 "$repo_dir/Tests/test_cr1000a_ppe_xlate.py" .
        rm -rf tmp/.packageinfo tmp/.targetinfo tmp/info
        ;;
    moca)
        require_source
        for p in moca-rtl9303-external-mdio moca-rtl9303-hisgmii 003-moca-board-integration; do
            git apply --check "$patch_dir/experimental/$p.patch"
            git apply "$patch_dir/experimental/$p.patch"
        done
        python3 "$repo_dir/Tests/test_cr1000a_rtl9303_mdio.py" .
        work=$(mktemp -d)
        trap 'rm -rf -- "$work"' EXIT
        fetch_pinned "$mxl_repo" "$mxl_rev" "$work/mxl"
        fetch_pinned "$luci_repo" "$luci_rev" "$work/luci"
        git -C "$work/mxl" apply "$patch_dir/experimental/mxl371x-linux-6.18-hwmon.patch"
        for f in kernel/phy-mxl371x/Makefile firmware/mxl-firmware/ccpu.elf.leucadia \
                 firmware/mxl-firmware/verizon-cr1000a/clink.bin; do
            [[ -s "$work/mxl/$f" ]] || fail "pinned MoCA source lacks $f"
        done
        [[ -s "$work/luci/luci-app-moca/Makefile" ]] || fail 'pinned luci-app-moca lacks Makefile'
        mkdir -p package/firmware
        rm -rf package/kernel/phy-mxl371x package/firmware/mxl-firmware package/luci-app-moca
        cp -r "$work/mxl/kernel/phy-mxl371x" package/kernel/phy-mxl371x
        cp -r "$work/mxl/firmware/mxl-firmware" package/firmware/mxl-firmware
        cp -r "$work/luci/luci-app-moca" package/luci-app-moca
        rm -rf tmp/.packageinfo tmp/.targetinfo tmp/info
        ;;
    config)
        check_config "${3:-false}"
        ;;
    collect)
        [[ "${WRT_HASH:-}" =~ ^[0-9a-f]{40}$ ]] || fail 'missing or invalid CI source revision'
        if [[ -n "${WRT_SOURCE_REV:-}" && "$WRT_HASH" != "$WRT_SOURCE_REV" ]]; then
            fail 'unexpected CI source revision'
        fi
        test_only=${3:-false}
        moca=${4:-false}
        [[ "$test_only" == true || "$test_only" == false ]] || fail 'collect requires a test boolean'
        [[ "$moca" == true || "$moca" == false ]] || fail 'collect MoCA flag must be true or false'
        check_config "$moca"
        rm -rf upload
        mkdir upload
        cp -- .config upload/resolved.config
        kver=$(kernel_version)
        printf 'openwrt=%s\nbuilder=%s\nvariant=ppe-xlate\nkernel=%s\nmoca=%s\nvf_assets=%s\n' \
            "$WRT_HASH" "${GITHUB_SHA:-local}" "$kver" "$moca" "$vf_rev" > upload/source.txt
        if [[ "$moca" == true ]]; then
            printf 'mxl371x=%s\nluci-app-moca=%s\n' "$mxl_rev" "$luci_rev" >> upload/source.txt
        fi
        if [[ "$test_only" == false ]]; then
            shopt -s nullglob
            target=bin/targets/qualcommax/ipq807x
            images=("$target"/*-verizon_cr1000a-squashfs-sysupgrade.bin)
            manifests=("$target"/*.manifest)
            [[ ${#images[@]} == 1 && -s "${images[0]}" ]] || fail 'expected exactly one CR1000A sysupgrade'
            [[ ${#manifests[@]} == 1 ]] || fail 'expected exactly one package manifest'
            grep -Eq "^kernel - ${kver//./\\.}([~ -]|$)" "${manifests[0]}" || fail "unexpected manifest kernel (expected $kver)"

            rootfs="$target/.cr1000a-ppe-xlate-root.squashfs"
            tar --extract --to-stdout --file "${images[0]}" sysupgrade-verizon_cr1000a/root > "$rootfs"
            checked=(kmod-dsa-rtl9303-spi cr1000a-recovery ipq-wifi-verizon_cr1000a
                     ath11k-firmware-qcn9074 ath11k-firmware-ipq8074 kmod-nft-offload)
            [[ "$moca" == true ]] && checked+=("${moca_packages[@]}")
            for pkg in "${checked[@]}"; do
                unsquashfs -cat "$rootfs" "lib/apk/packages/$pkg.list" > /dev/null \
                    || fail "missing $pkg in CR1000A-PPE-XLATE rootfs"
            done
            wifi_list=$(unsquashfs -cat "$rootfs" lib/apk/packages/ipq-wifi-verizon_cr1000a.list)
            grep -Fq 'lib/firmware/ath11k/IPQ8074/hw2.0/board-2.bin' <<< "$wifi_list" \
                || fail 'ipq-wifi-verizon_cr1000a missing IPQ8074/hw2.0/board-2.bin'
            grep -Fq 'lib/firmware/ath11k/QCN9074/hw1.0/board-2.bin' <<< "$wifi_list" \
                || fail 'ipq-wifi-verizon_cr1000a missing QCN9074/hw1.0/board-2.bin'
            got_ipq_bdf=$(unsquashfs -cat "$rootfs" lib/firmware/ath11k/IPQ8074/hw2.0/board-2.bin | sha256sum | awk '{print $1}')
            [[ "$got_ipq_bdf" == "$bdf_ipq8074_sha256" ]] \
                || fail "unexpected IPQ8074 board-2.bin sha256: $got_ipq_bdf"
            got_qcn_bdf=$(unsquashfs -cat "$rootfs" lib/firmware/ath11k/QCN9074/hw1.0/board-2.bin | sha256sum | awk '{print $1}')
            [[ "$got_qcn_bdf" == "$bdf_qcn9074_sha256" ]] \
                || fail "unexpected QCN9074 board-2.bin sha256: $got_qcn_bdf"
            ! unsquashfs -cat "$rootfs" "lib/apk/packages/kmod-nss-wifi-drv.list" > /dev/null 2>&1 \
                || fail 'unexpected kmod-nss-wifi-drv in ppe-xlate rootfs'
            unsquashfs -cat "$rootfs" lib/upgrade/api-verizon.sh > /dev/null \
                || fail 'missing lib/upgrade/api-verizon.sh in rootfs'
            unsquashfs -cat "$rootfs" usr/sbin/cr1000a-recovery > /dev/null \
                || fail 'missing usr/sbin/cr1000a-recovery in rootfs'
            wireless=$(unsquashfs -cat "$rootfs" lib/wifi/mac80211.uc)
            grep -Fq 'verizon,cr1000a' <<< "$wireless" || fail 'missing CR1000A wireless defaults'
            grep -Fq "band_name == '6g' ? 1 : 0" <<< "$wireless" || fail 'missing 6G disabled / 2.4G+5G enabled default'
            boot_defaults=$(unsquashfs -cat "$rootfs" etc/uci-defaults/12-cr1000a-defaults)
            grep -Fq "flow_offloading_hw='1'" <<< "$boot_defaults" || fail 'missing flow_offloading_hw default'
            grep -Fq 'cr1000a_wan_pause' <<< "$boot_defaults" || fail 'missing WAN pause disable default'

            fit="$target/.cr1000a-ppe-xlate-kernel.itb"
            dtb="$target/.cr1000a-ppe-xlate.dtb"
            tar --extract --to-stdout --file "${images[0]}" sysupgrade-verizon_cr1000a/kernel > "$fit"
            [[ "$(fdtget -t s "$fit" /configurations default)" == config@verizon_cr1000a ]] \
                || fail 'unexpected FIT default configuration'
            dumpimage -T flat_dt -p 0 -o "$target/.cr1000a-ppe-xlate-kernel.gz" "$fit"
            python3 -c 'import gzip, sys; data = gzip.open(sys.argv[1]).read(); assert b"blk_nvmem" in data, "kernel lacks CONFIG_NVMEM_BLOCK (blk_nvmem)"' \
                "$target/.cr1000a-ppe-xlate-kernel.gz"
            dumpimage -T flat_dt -p 1 -o "$dtb" "$fit"
            python3 "$repo_dir/Tests/test_cr1000a_ppe_xlate.py" --dtb "$dtb" ${moca:+--moca="$moca"}

            cp -- "${images[0]}" "${manifests[0]}" upload/
        fi
        (cd upload && sha256sum -- * > sha256sums)
        ;;
    *) fail "unknown action: $action" ;;
esac
