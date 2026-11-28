#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 VIKINGYFY

FEEDS_PATH="./feeds"
PACKAGE_PATH="./package"

#修补命令统一入口：FIX <名称> <守卫目录> <命令...>
#守卫目录不存在时直接跳过，保证在 bash -e 下不中断
FIX() {
	local NAME=$1
	local GUARD=$2
	shift 2

	[ -d "$GUARD" ] || return 0

	echo " "
	if "$@"; then
		echo "$NAME has been fixed!"
	else
		echo "$NAME fix failed; continuing!"
	fi
}

#修改argon主题字体和颜色
FIX "theme-argon" "$PACKAGE_PATH/luci-theme-argon" sed -i \
	"s/primary '.*'/primary '#31a1a1'/g; s/'0.2'/'0.5'/g; s/'none'/'bing'/g; s/'600'/'normal'/g" \
	"$PACKAGE_PATH/luci-theme-argon/luci-app-argon-config/root/etc/config/argon"

#修改aurora菜单式样
FIX "theme-aurora" "$PACKAGE_PATH/luci-app-aurora-config" find \
	"$PACKAGE_PATH/luci-app-aurora-config/root/usr/share/aurora/" -type f -name '*.template' -exec sed -i \
	"s/nav_type '.*'/nav_type 'dropdown'/g; s/struct_radius_base '.*'/struct_radius_base '0.125rem'/g" {} +

#修改mini-diskmanager菜单位置
FIX "mini-diskmanager" "$PACKAGE_PATH/luci-app-mini-diskmanager" sed -i "s/services/system/g" \
	"$PACKAGE_PATH/luci-app-mini-diskmanager/luci-app-mini-diskmanager/root/usr/share/luci/menu.d/luci-app-mini-diskmanager.json"

#修改natmapt菜单位置
FIX "natmapt" "$PACKAGE_PATH/luci-app-natmapt" sed -i "s/network/services/g" \
	"$PACKAGE_PATH/luci-app-natmapt/root/usr/share/luci/menu.d/luci-app-natmap.json"

#修复Rust编译失败
FIX "rust" "$FEEDS_PATH/packages/lang/rust" sed -i 's/ci-llvm=true/ci-llvm=false/g' \
	"$FEEDS_PATH/packages/lang/rust/Makefile"

#修复 qualcommax 7.3 缺失 IPQ8074 CMN PLL 补丁（导致 qca_edma 报 no nss_edma_clk rate 无网口、NSS NoC 时钟异常）
QUALCOMMAX_P618="./target/linux/qualcommax/patches-6.18"
QUALCOMMAX_P73="./target/linux/qualcommax/patches-7.3"
if [ -d "$QUALCOMMAX_P73" ] && [ -d "$QUALCOMMAX_P618" ] && [ ! -f "$QUALCOMMAX_P73/0084-04-Add-IPQ8074-CMN-PLL.patch" ]; then
	echo " "
	echo "Syncing missing IPQ8074 CMN PLL / port5 / WCSS recovery patches to qualcommax patches-7.3..."
	for PATCH_FILE in \
		0084-01-Correct-IPQ8074-NSS-NoC-rate.patch \
		0084-02-Allow-CMN-PLL-bias-clocks.patch \
		0084-03-Align-CMN-PLL-inputs-with-binding.patch \
		0084-04-Add-IPQ8074-CMN-PLL.patch \
		0122-arm64-dts-ipq8074-add-CPU-clock.patch \
		0147-arm64-dts-qcom-ipq8074-add-uniphy-clocks-to-gcc.patch \
		0902-arm64-dts-ipq8074-add-label-to-clocks.patch \
		0921-clk-qcom-gcc-ipq8074-add-uniphy1-sgmii-rates-for-port5.patch
	do
		cp -f "$QUALCOMMAX_P618/$PATCH_FILE" "$QUALCOMMAX_P73/$PATCH_FILE" || exit 1
	done
	if [ -f "$QUALCOMMAX_P618/0819-remoteproc-qcom-wcss-sec-don-t-hold-recovery-for-a-coredump.patch" ] && \
	   [ ! -f "$QUALCOMMAX_P73/0821-remoteproc-qcom-wcss-sec-don-t-hold-recovery-for-a-coredump.patch" ]; then
		cp -f "$QUALCOMMAX_P618/0819-remoteproc-qcom-wcss-sec-don-t-hold-recovery-for-a-coredump.patch" \
			"$QUALCOMMAX_P73/0821-remoteproc-qcom-wcss-sec-don-t-hold-recovery-for-a-coredump.patch" || exit 1
	fi
	echo "qualcommax 7.3 CMN PLL patches have been synced!"
fi
