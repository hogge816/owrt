#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail

readonly source_rev=23a1cd30b1a3bc3dabe6d1560ee2d2a5d28a3310
readonly device=CONFIG_TARGET_DEVICE_qualcommax_ipq807x_DEVICE_verizon_cr1000a=y
readonly repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)

fail() { printf 'CR1000A: %s\n' "$*" >&2; exit 1; }

check_config() {
    local symbol devices
    for symbol in CONFIG_TARGET_qualcommax=y CONFIG_TARGET_qualcommax_ipq807x=y \
                  CONFIG_TARGET_MULTI_PROFILE=y CONFIG_PACKAGE_kmod-nss-wifi-drv=y \
                  CONFIG_ATH11K_NSS_WIFI=y; do
        grep -Fxq "$symbol" .config || fail "resolved config requires $symbol"
    done
    devices=$(grep -E '^CONFIG_TARGET_DEVICE_.*=y$' .config || true)
    [[ "$devices" == "$device" ]] || fail 'resolved config must select only the CR1000A'
}

[[ $# -ge 2 ]] || fail 'usage: CR1000A-6.18.sh <apply|config|collect> <source-dir> [true|false]'
action=$1
cd -- "$2"
case "$action" in
    apply)
        [[ "$(git rev-parse HEAD)" == "$source_rev" ]] || fail 'unexpected OpenWrt source revision'
        grep -Fxq 'KERNEL_PATCHVER:=6.18' target/linux/qualcommax/Makefile || fail 'unexpected qualcommax kernel series'
        grep -Fxq 'LINUX_VERSION-6.18 = .60' target/linux/generic/kernel-6.18 || fail 'unexpected kernel point release'
        first_patch="$repo_dir/Patches/CR1000A-6.18/001-ppe-cascaded-ingress-bridge-mac.patch"
        git apply --check "$first_patch"
        git apply "$first_patch"
        python3 "$repo_dir/Tests/test_cr1000a_ppe.py" .
        ;;
    config)
        check_config
        ;;
    collect)
        [[ "${WRT_HASH:-}" == "$source_rev" ]] || fail 'unexpected CI source revision'
        check_config
        [[ "${3:-}" == true || "${3:-}" == false ]] || fail 'collect requires a config-only boolean'
        mkdir upload
        cp -- .config upload/resolved.config
        printf 'openwrt=%s\nbuilder=%s\n' "$WRT_HASH" "${GITHUB_SHA:-local}" > upload/source.txt
        if [[ "$3" == false ]]; then
            shopt -s nullglob
            target=bin/targets/qualcommax/ipq807x
            images=("$target"/*-verizon_cr1000a-squashfs-sysupgrade.bin)
            manifests=("$target"/*.manifest)
            [[ ${#images[@]} == 1 && -s "${images[0]}" ]] || fail 'expected exactly one CR1000A sysupgrade'
            [[ ${#manifests[@]} == 1 ]] || fail 'expected exactly one package manifest'
            grep -Eq '^kernel - 6\.18\.60([~ -]|$)' "${manifests[0]}" || fail 'unexpected manifest kernel'

            # A multi-profile target manifest may omit packages specific to the board.
            # Verify the actual sysupgrade, and do not offer an untested factory image.
            rootfs="$target/.cr1000a-root-checked.squashfs"
            tar --extract --to-stdout --file "${images[0]}" sysupgrade-verizon_cr1000a/root > "$rootfs"
            for pkg in kmod-dsa-rtl9303-spi kmod-nss-wifi-drv ipq-wifi-verizon_cr1000a \
                       ath11k-firmware-qcn9074-ddwrt nikki ddns-go rtp2httpd miniupnpd-nftables; do
                unsquashfs -cat "$rootfs" "lib/apk/packages/$pkg.list" > /dev/null \
                    || fail "missing $pkg in CR1000A rootfs"
            done

            cp -- "${images[0]}" "${manifests[0]}" upload/
        fi
        (cd upload && sha256sum -- * > sha256sums)
        ;;
    *) fail "unknown action: $action" ;;
esac
