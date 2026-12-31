#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail

readonly device=CONFIG_TARGET_DEVICE_qualcommax_ipq807x_DEVICE_verizon_cr1000a=y
readonly repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
readonly patch_dir="$repo_dir/Patches/CR1000A-6.18"
readonly vantage_rev=c17fd6bc6369f9ba9a4d917eeaf8e1c909ddef78
readonly vantage_packages=(luci-theme-vantage luci-app-vantage)
readonly maofan_rev=89b5af1e742555a44489b7154c128337ea28db13
readonly maofan_packages=(luci-theme-maofan luci-app-maofan maofan-data maofan-stun)

# Optional MoCA stage: pinned upstream packages, never floating HEAD.
readonly mxl_repo=${CR1000A_MXL_REPO:-https://github.com/tsg2k2/kmod-phy-mxl371x.git}
readonly mxl_rev=cea457325c9d0f0b3057092e32e6a084e67fec73
readonly luci_repo=${CR1000A_LUCI_MOCA_REPO:-https://github.com/tsg2k2/luci-app-moca.git}
readonly luci_rev=3e58e6f0ac7682ad7d0df5526ac52ac0ebe5bc70
readonly moca_packages=(kmod-phy-mxl371x mxl-firmware mxl-firmware-verizon-cr1000a luci-app-moca)

fail() { printf 'CR1000A: %s\n' "$*" >&2; exit 1; }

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
    kernel_version > /dev/null
}

# Fetch exactly one pinned commit of a repository into $3.
fetch_pinned() {
    local url=$1 rev=$2 dest=$3
    git init -q "$dest"
    git -C "$dest" fetch -q --depth 1 "$url" "$rev"
    git -C "$dest" checkout -q --detach FETCH_HEAD
    [[ "$(git -C "$dest" rev-parse HEAD)" == "$rev" ]] || fail "unexpected revision from $url"
}

check_config() {
    local symbol devices pkg
    for symbol in CONFIG_TARGET_qualcommax=y CONFIG_TARGET_qualcommax_ipq807x=y \
                  CONFIG_TARGET_MULTI_PROFILE=y CONFIG_PACKAGE_kmod-nss-wifi-drv=y \
                  CONFIG_ATH11K_NSS_WIFI=y; do
        grep -Fxq "$symbol" .config || fail "resolved config requires $symbol"
    done
    devices=$(grep -E '^CONFIG_TARGET_DEVICE_.*=y$' .config || true)
    [[ "$devices" == "$device" ]] || fail 'resolved config must select only the CR1000A'
    if [[ "${WRT_THEME:-}" == vantage ]]; then
        for pkg in "${vantage_packages[@]}"; do
            grep -Fxq "CONFIG_PACKAGE_$pkg=y" .config || fail "Vantage build requires CONFIG_PACKAGE_$pkg=y"
        done
    elif [[ "${WRT_THEME:-}" == maofan ]]; then
        for pkg in "${maofan_packages[@]}"; do
            grep -Fxq "CONFIG_PACKAGE_$pkg=y" .config || fail "Maofan build requires CONFIG_PACKAGE_$pkg=y"
        done
    fi
    if [[ "${1:-false}" == true ]]; then
        for pkg in "${moca_packages[@]}"; do
            grep -Fxq "CONFIG_PACKAGE_$pkg=y" .config || fail "MoCA build requires CONFIG_PACKAGE_$pkg=y"
        done
    fi
}

check_recovery_config() {
    local symbol
    for symbol in CONFIG_TARGET_qualcommax=y CONFIG_TARGET_qualcommax_ipq807x=y \
                  CONFIG_TARGET_qualcommax_ipq807x_DEVICE_verizon_cr1000a=y \
                  CONFIG_TARGET_ROOTFS_INITRAMFS=y CONFIG_PACKAGE_kmod-dsa-rtl9303-spi=y \
                  CONFIG_PACKAGE_cr1000a-recovery=y CONFIG_PACKAGE_sgdisk=y \
                  CONFIG_PACKAGE_e2fsprogs=y CONFIG_PACKAGE_losetup=y \
                  CONFIG_PACKAGE_luci=y; do
        grep -Fxq "$symbol" .config || fail "recovery config requires $symbol"
    done
    for symbol in CONFIG_TARGET_MULTI_PROFILE=y CONFIG_PACKAGE_kmod-nss-wifi-drv=y \
                  CONFIG_PACKAGE_nikki=y CONFIG_PACKAGE_sing-box=y; do
        ! grep -Fxq "$symbol" .config || fail "recovery config forbids $symbol"
    done
}

verify_recovery_fit() (
    local file=$1 bytes header size scratch fit config kernel fdt image hash algo expected actual byte
    local index=0 found_kernel=0 found_fdt=0 found_hash
    [[ -f "$file" ]] || fail 'recovery FIT file missing'
    bytes=$(wc -c < "$file")
    (( bytes >= 1024 && bytes <= 20971520 )) || fail "recovery FIT size $bytes exceeds 20 MiB limit"
    header=$(od -An -tx1 -N8 "$file" | tr -d ' \n')
    [[ "${header%????????}" == d00dfeed ]] || fail 'recovery FIT bad FDT magic'
    size=$((16#${header#????????}))
    (( size >= 1024 && size <= bytes )) || fail "recovery FIT header size $size invalid for $bytes bytes"
    scratch=$(mktemp -d)
    trap 'rm -rf -- "$scratch"' EXIT
    fit="$scratch/image.itb"
    head -c "$size" "$file" > "$fit"
    [[ "$(wc -c < "$fit")" -eq "$size" ]] || fail 'recovery FIT truncated'
    config=$(fdtget -t s "$fit" /configurations default) || fail 'recovery FIT missing default config'
    [[ "$config" == config@verizon_cr1000a ]] || fail "unexpected recovery FIT default config: $config"
    kernel=$(fdtget -t s "$fit" "/configurations/$config" kernel) || fail 'recovery FIT missing kernel'
    fdt=$(fdtget -t s "$fit" "/configurations/$config" fdt) || fail 'recovery FIT missing fdt'
    [[ -n "$kernel" && -n "$fdt" && "$kernel" != "$fdt" ]] || fail 'recovery FIT invalid kernel/fdt names'
    for image in $(fdtget -l "$fit" /images); do
        case "$image" in
            "$kernel")
                [[ "$(fdtget -t s "$fit" "/images/$image" type)" == kernel ]] || fail "recovery FIT $image type != kernel"
                found_kernel=1
                ;;
            "$fdt")
                [[ "$(fdtget -t s "$fit" "/images/$image" type)" == flat_dt ]] || fail "recovery FIT $image type != flat_dt"
                found_fdt=1
                ;;
        esac
        dumpimage -T flat_dt -p "$index" -o "$scratch/$image" "$fit" > /dev/null || fail "dumpimage failed for $image"
        found_hash=0
        for hash in $(fdtget -l "$fit" "/images/$image"); do
            algo=$(fdtget -t s "$fit" "/images/$image/$hash" algo 2>/dev/null) || continue
            [[ "$algo" == sha1 ]] || continue
            expected=''
            for byte in $(fdtget -t bx "$fit" "/images/$image/$hash" value); do
                expected+=$(printf '%02x' "0x$byte")
            done
            actual=$(sha1sum "$scratch/$image")
            [[ "$expected" == "${actual%% *}" ]] || fail "recovery FIT sha1 mismatch for $image"
            found_hash=1
        done
        [[ "$found_hash" == 1 ]] || fail "recovery FIT missing sha1 hash for $image"
        if [[ "$image" == "$fdt" ]]; then
            case "$(fdtget -t s "$scratch/$image" / compatible)" in
                verizon,cr1000a|verizon,cr1000a\ *) ;;
                *) fail 'recovery FIT DTB compatible is not verizon,cr1000a' ;;
            esac
        fi
        index=$((index + 1))
    done
    [[ "$found_kernel" == 1 && "$found_fdt" == 1 ]] || fail 'recovery FIT missing kernel or fdt image'
)

[[ $# -ge 2 ]] || fail 'usage: CR1000A-6.18.sh <apply|vantage|maofan|moca|config|collect> <source-dir> [args]'
action=$1
cd -- "$2"
case "$action" in
    apply)
        require_source
        for p in 001-ppe-cascaded-ingress-bridge-mac 002-wifi-cn-defaults \
                 003-cr1000a-dts-boot-cleanups 004-nss-common-sync-state \
                 005-cr1000a-boot-defaults 006-wifi-ap-bridge-mcast-ucast; do
            git apply --check "$patch_dir/$p.patch"
            git apply "$patch_dir/$p.patch"
        done
        if grep -Rq 'dma_sync_single_for_device.*ring_base_paddr' package/kernel/mac80211/patches/ath11k/ 2>/dev/null; then
            printf 'CR1000A: upstream already includes ath11k SRNG cache clean, skipping 007\n'
        else
            git apply --check "$patch_dir/007-ath11k-srng-cache-clean.patch"
            git apply "$patch_dir/007-ath11k-srng-cache-clean.patch"
        fi
        if grep -Rq 'flow_offload_stats_sync' target/linux/generic/ 2>/dev/null; then
            printf 'CR1000A: upstream already includes flowtable final stats sync, skipping 008\n'
        else
            git apply --check "$patch_dir/008-flowtable-final-stats-sync.patch"
            git apply "$patch_dir/008-flowtable-final-stats-sync.patch"
        fi
        python3 "$repo_dir/Tests/test_cr1000a_ppe.py" .
        python3 "$repo_dir/Tests/test_cr1000a_boot_optimizations.py" .
        ;;
    vantage)
        require_source
        work=$(mktemp -d)
        trap 'rm -rf -- "$work"' EXIT
        fetch_pinned https://github.com/anothaDev/luci-theme-vantage.git "$vantage_rev" "$work/vantage"
        for pkg in "${vantage_packages[@]}"; do
            [[ -s "$work/vantage/$pkg/Makefile" ]] || fail "pinned Vantage source lacks $pkg"
            [[ ! -e "package/$pkg" ]] || fail "duplicate package/$pkg"
            cp -r -- "$work/vantage/$pkg" "package/$pkg"
        done
        ;;
    maofan)
        require_source
        work=$(mktemp -d)
        trap 'rm -rf -- "$work"' EXIT
        fetch_pinned https://github.com/huladabang/luci-theme-maofan.git "$maofan_rev" "$work/maofan"
        for pkg in "${maofan_packages[@]}"; do
            [[ -s "$work/maofan/packages/$pkg/Makefile" ]] || fail "pinned Maofan source lacks $pkg"
            [[ ! -e "package/$pkg" ]] || fail "duplicate package/$pkg"
            cp -r -- "$work/maofan/packages/$pkg" "package/$pkg"
        done
        cat > package/luci-theme-maofan/root/etc/uci-defaults/30-luci-theme-maofan <<'EOF'
#!/bin/sh
uci -q set luci.themes.Maofan=/luci-static/maofan
cur="$(uci -q get luci.main.mediaurlbase)"
if [ -z "$cur" ] || [ ! -d "/www$cur" ]; then
	uci -q set luci.main.mediaurlbase=/luci-static/maofan
fi
uci commit luci
exit 0
EOF
        chmod 0755 package/luci-theme-maofan/root/etc/uci-defaults/30-luci-theme-maofan
        ;;
    moca)
        # Opt-in only (MOCA workflow input). Needs network; run after `apply`.
        require_source
        for p in moca-rtl9303-external-mdio moca-rtl9303-hisgmii 003-moca-board-integration; do
            git apply --check "$patch_dir/experimental/$p.patch"
            git apply "$patch_dir/experimental/$p.patch"
        done
        python3 "$repo_dir/Tests/test_cr1000a_rtl9303_mdio.py" .
        work=$(mktemp -d)
        trap 'rm -rf "$work"' EXIT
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
        # Force OpenWrt defconfig to rescan newly added packages and ipq807x.mk.
        rm -rf tmp/.packageinfo tmp/.targetinfo tmp/info
        ;;
    config)
        if [[ "${WRT_CONFIG:-}" == CR1000A-6.18-RECOVERY ]]; then
            check_recovery_config
        else
            check_config "${3:-false}"
        fi
        ;;
    collect)
        [[ "${WRT_HASH:-}" =~ ^[0-9a-f]{40}$ ]] || fail 'missing or invalid CI source revision'
        if [[ -n "${WRT_SOURCE_REV:-}" && "$WRT_HASH" != "$WRT_SOURCE_REV" ]]; then
            fail 'unexpected CI source revision'
        fi
        [[ "${3:-}" == true || "${3:-}" == false ]] || fail 'collect requires a config-only boolean'
        moca=${4:-false}
        [[ "$moca" == true || "$moca" == false ]] || fail 'collect MoCA flag must be true or false'
        if [[ "${WRT_CONFIG:-}" == CR1000A-6.18-RECOVERY ]]; then
            check_recovery_config
            mkdir upload
            cp -- .config upload/resolved.config
            printf 'openwrt=%s\nbuilder=%s\nrecovery=true\n' "$WRT_HASH" "${GITHUB_SHA:-local}" > upload/source.txt
            if [[ -f target/linux/generic/kernel-6.18 ]]; then
                printf 'kernel=%s\n' "$(kernel_version)" >> upload/source.txt
            fi
            if [[ "$3" == false ]]; then
                shopt -s nullglob
                target=bin/targets/qualcommax/ipq807x
                fit_images=("$target"/*-verizon_cr1000a-initramfs-uImage.itb)
                manifests=("$target"/*.manifest)
                [[ ${#fit_images[@]} == 1 && -s "${fit_images[0]}" ]] || fail 'expected exactly one CR1000A initramfs recovery FIT'
                verify_recovery_fit "${fit_images[0]}"
                cp -- "${fit_images[0]}" upload/
                [[ ${#manifests[@]} == 1 ]] && cp -- "${manifests[0]}" upload/
            fi
            (cd upload && sha256sum -- * > sha256sums)
            exit 0
        fi
        check_config "$moca"
        mkdir upload
        cp -- .config upload/resolved.config
        printf 'openwrt=%s\nbuilder=%s\nmoca=%s\n' "$WRT_HASH" "${GITHUB_SHA:-local}" "$moca" > upload/source.txt
        if [[ -f target/linux/generic/kernel-6.18 ]]; then
            printf 'kernel=%s\n' "$(kernel_version)" >> upload/source.txt
        fi
        if [[ "${WRT_THEME:-}" == vantage ]]; then
            printf 'vantage=%s\n' "$vantage_rev" >> upload/source.txt
        elif [[ "${WRT_THEME:-}" == maofan ]]; then
            printf 'maofan=%s\n' "$maofan_rev" >> upload/source.txt
        fi
        if [[ "$moca" == true ]]; then
            printf 'mxl371x=%s\nluci-app-moca=%s\n' "$mxl_rev" "$luci_rev" >> upload/source.txt
        fi
        if [[ "$3" == false ]]; then
            shopt -s nullglob
            target=bin/targets/qualcommax/ipq807x
            images=("$target"/*-verizon_cr1000a-squashfs-sysupgrade.bin)
            manifests=("$target"/*.manifest)
            [[ ${#images[@]} == 1 && -s "${images[0]}" ]] || fail 'expected exactly one CR1000A sysupgrade'
            [[ ${#manifests[@]} == 1 ]] || fail 'expected exactly one package manifest'
            kver=$(kernel_version)
            grep -Eq "^kernel - ${kver//./\\.}([~ -]|$)" "${manifests[0]}" || fail "unexpected manifest kernel (expected $kver)"

            # A multi-profile target manifest may omit packages specific to the board.
            # Verify the actual sysupgrade, and do not offer an untested factory image.
            rootfs="$target/.cr1000a-root-checked.squashfs"
            tar --extract --to-stdout --file "${images[0]}" sysupgrade-verizon_cr1000a/root > "$rootfs"
            checked=(kmod-dsa-rtl9303-spi kmod-nss-wifi-drv ipq-wifi-verizon_cr1000a
                     ath11k-firmware-qcn9074-ddwrt nikki ddns-go rtp2httpd miniupnpd-nftables)
            [[ "$moca" == true ]] && checked+=("${moca_packages[@]}")
            if [[ "${WRT_THEME:-}" == vantage ]]; then
                checked+=("${vantage_packages[@]}")
                defaults=$(unsquashfs -cat "$rootfs" etc/uci-defaults/30_luci-theme-vantage)
                grep -Fq 'luci.main.mediaurlbase=/luci-static/vantage' <<< "$defaults" \
                    || fail 'missing Vantage first-boot default'
            elif [[ "${WRT_THEME:-}" == maofan ]]; then
                checked+=("${maofan_packages[@]}")
                defaults=$(unsquashfs -cat "$rootfs" etc/uci-defaults/30-luci-theme-maofan)
                grep -Fq 'luci.main.mediaurlbase=/luci-static/maofan' <<< "$defaults" \
                    || fail 'missing Maofan first-boot default'
            fi
            for pkg in "${checked[@]}"; do
                unsquashfs -cat "$rootfs" "lib/apk/packages/$pkg.list" > /dev/null \
                    || fail "missing $pkg in CR1000A rootfs"
            done
            wireless=$(unsquashfs -cat "$rootfs" lib/wifi/mac80211.uc)
            grep -Fq '== "verizon,cr1000a"' <<< "$wireless" || fail 'missing CR1000A wireless defaults'
            grep -Fq "cr1000a ? 'US'" <<< "$wireless" || fail 'missing CR1000A US regulatory default'
            grep -Fq 'cr1000a && band_name' <<< "$wireless" || fail 'missing 6 GHz default disable'
            grep -Fq "channel = '36'" <<< "$wireless" || fail 'missing 5 GHz channel 36 default'
            grep -Fq "htmode = 'HE160'" <<< "$wireless" || fail 'missing 5 GHz HE160 default'
            wifi_ap_ucode=$(unsquashfs -cat "$rootfs" usr/share/ucode/wifi/ap.uc)
            grep -Fq 'bridge_mcast_to_ucast_off(config.network_bridge)' <<< "$wifi_ap_ucode" \
                || fail 'missing bridge multicast-to-unicast hairpin check in ap.uc'
            boot_defaults=$(unsquashfs -cat "$rootfs" etc/uci-defaults/12-cr1000a-defaults)
            grep -Fq "anon_mount='0'" <<< "$boot_defaults" || fail 'missing CR1000A anon_mount disable'
            grep -Fq 'cn.ntp.org.cn' <<< "$boot_defaults" || fail 'missing cn.ntp.org.cn rebind whitelist'
            grep -Fq 'cr1000a_wan_pause' <<< "$boot_defaults" || fail 'missing CR1000A WAN pause disable'
            threaded_napi=$(unsquashfs -cat "$rootfs" etc/init.d/threaded_napi)
            grep -Fq '/sys/class/net/eth0/threaded' <<< "$threaded_napi" || fail 'missing eth0 threaded NAPI init'
            firewall=$(unsquashfs -cat "$rootfs" etc/config/firewall)
            for option in flow_offloading flow_offloading_hw; do
                grep -Eq "^[[:space:]]*option[[:space:]]+$option[[:space:]]+'?1'?[[:space:]]*$" <<< "$firewall" \
                    || fail "missing enabled firewall option $option"
            done
            nss=$(unsquashfs -cat "$rootfs" etc/config/nss-wifi)
            grep -Eq "^[[:space:]]*option[[:space:]]+offload[[:space:]]+'?1'?[[:space:]]*$" <<< "$nss" \
                || fail 'NSS offload is not enabled by default'
            [[ "$(unsquashfs -cat "$rootfs" usr/share/nss-wifi/wlan)" == 1 ]] || fail 'NSS lacks WLAN support'

            if [[ "$moca" == true ]]; then
                for f in "lib/modules/$kver/mxl371x.ko" "lib/modules/$kver/rtl9303-pcs.ko" \
                         lib/firmware/ccpu.elf.leucadia lib/firmware/{clink,mcast,rlapm,endet,sapm,rssi,platform}.bin; do
                    unsquashfs -cat "$rootfs" "$f" > /dev/null || fail "missing MoCA file $f"
                done
                fit="$target/.cr1000a-kernel.itb"
                dtb="$target/.cr1000a-moca.dtb"
                tar --extract --to-stdout --file "${images[0]}" sysupgrade-verizon_cr1000a/kernel > "$fit"
                [[ "$(fdtget -t s "$fit" /configurations default)" == config@verizon_cr1000a ]] \
                    || fail 'unexpected FIT default configuration'
                dumpimage -T flat_dt -p 1 -o "$dtb" "$fit"
                python3 "$repo_dir/Tests/test_cr1000a_moca_dtb.py" "$dtb"
            fi

            cp -- "${images[0]}" "${manifests[0]}" upload/
        fi
        (cd upload && sha256sum -- * > sha256sums)
        ;;
    *) fail "unknown action: $action" ;;
esac
