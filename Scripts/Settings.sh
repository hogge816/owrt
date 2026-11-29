#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 VIKINGYFY

#移除luci-app-attendedsysupgrade
find ./feeds/luci/collections/ -type f -name "Makefile" -exec sed -i "/attendedsysupgrade/d" {} +
#修改默认主题
find ./feeds/luci/collections/ -type f -name "Makefile" -exec sed -i "s/luci-theme-bootstrap/luci-theme-$WRT_THEME/g" {} +
#修改immortalwrt.lan关联IP
find ./feeds/luci/modules/luci-mod-system/ -type f -name "flash.js" -exec sed -i "s/192\.168\.[0-9]*\.[0-9]*/$WRT_IP/g" {} +
#添加编译日期标识
find ./feeds/luci/modules/luci-mod-status/ -type f -name "10_system.js" -exec sed -i "s/(\(luciversion || ''\))/(\1) + (' \/ $WRT_MARK-$WRT_DATE')/g" {} +
#在状态->系统概览中显示温度、CPU使用率及 PPE/NSS 加速状态与连接数
SYS_JS=$(find ./feeds/luci/modules/luci-mod-status/ -type f -name "10_system.js" | head -n 1)
if [ -n "$SYS_JS" ] && [ -f "$SYS_JS" ]; then
	python3 - "$SYS_JS" <<'PY'
import sys

path = sys.argv[1]
with open(path, 'r', encoding='utf-8') as f:
    src = f.read()

if 'callPpeNssStatus' in src:
    sys.exit(0)

rpc_decl = """var callPpeNssStatus = rpc.declare({
	object: 'luci.ppe_nss',
	method: 'getStatus'
});

"""

render_inject = """		var ppenss = data[data.length - 1] || {};
		if (ppenss.temp && fields.indexOf(_('Temperature')) === -1) {
			fields.splice(6, 0, _('Temperature'), ppenss.temp);
		}
		if (ppenss.cpu_usage && fields.indexOf(_('CPU usage (%)')) === -1) {
			fields.push(_('CPU usage (%)'), ppenss.cpu_usage);
		}
		if (ppenss.ppe && ppenss.ppe.present) {
			var ppeState = ppenss.ppe.enabled ? '已启用' : '未启用';
			var ppeText = ppeState + ' · 活跃连接 ' + (ppenss.ppe.active || 0) +
				' (IPv4: ' + (ppenss.ppe.ipv4 || 0) +
				', IPv6: ' + (ppenss.ppe.ipv6 || 0) +
				', 累计: ' + (ppenss.ppe.offloaded || 0) + ')';
			fields.push('PPE 硬件加速', ppeText);
		}
		if (ppenss.nss && ppenss.nss.present) {
			var nssFw = ppenss.nss.firmware ? ' (FW ' + ppenss.nss.firmware + ')' : '';
			var nssText;
			if (ppenss.nss.running) {
				nssText = '运行中' + nssFw + ' · 活跃连接 ' + (ppenss.nss.active || 0) +
					' (IPv4: ' + (ppenss.nss.ipv4 || 0) +
					', IPv6: ' + (ppenss.nss.ipv6 || 0) +
					', 桥接: ' + (ppenss.nss.bridged || 0) +
					', 累计: ' + (ppenss.nss.pushed || 0) + ')';
			} else if (ppenss.nss.enabled) {
				nssText = '已启用 (未运行)' + nssFw;
			} else {
				nssText = '未启用';
			}
			fields.push('NSS 无线加速', nssText);
		}

"""

assert 'return baseclass.extend({' in src, '10_system.js: missing baseclass.extend'
assert "uci.load('system')" in src, '10_system.js: missing uci.load'
assert "var table = E('table'," in src, '10_system.js: missing table creation'

src = src.replace('return baseclass.extend({', rpc_decl + 'return baseclass.extend({', 1)
src = src.replace("uci.load('system')", "uci.load('system'),\n\t\t\tL.resolveDefault(callPpeNssStatus(), {})", 1)
src = src.replace("var table = E('table',", render_inject + "\t\tvar table = E('table',", 1)

with open(path, 'w', encoding='utf-8') as f:
    f.write(src)
print('Patched 10_system.js with PPE/NSS status overview!')
PY
fi

WIFI_UC="./package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc"
if [ -f "$WIFI_UC" ]; then
	#修改WIFI名称
	sed -i "s/ssid='.*'/ssid='$WRT_SSID'/g" $WIFI_UC
	#修改WIFI密码
	sed -i "s/key='.*'/key='$WRT_WORD'/g" $WIFI_UC
	#默认开启WIFI并配置国家码与加密方式（上游 OpenWrt 默认 disabled='1' 且 encryption='none'）
	sed -i "s/country='\${country || ''}'/country='\${country || 'CN'}'/g" $WIFI_UC
	sed -i "s/disabled='.*'/disabled='0'/g" $WIFI_UC
	if [ -n "$WRT_WORD" ] && [ "$WRT_WORD" != "none" ]; then
		sed -i "s/encryption = 'none';/encryption = 'psk2+ccmp';/g" $WIFI_UC
		sed -i "s/encryption = 'owe';/encryption = 'sae';/g" $WIFI_UC
	fi
fi

CFG_FILE="./package/base-files/files/bin/config_generate"
#修改默认IP地址
sed -i "s/192\.168\.[0-9]*\.[0-9]*/$WRT_IP/g" $CFG_FILE
#修改默认主机名
sed -i "s/hostname='.*'/hostname='$WRT_NAME'/g" $CFG_FILE

#配置文件修改
echo "CONFIG_PACKAGE_luci=y" >> ./.config
echo "CONFIG_LUCI_LANG_zh_Hans=y" >> ./.config
echo "CONFIG_PACKAGE_luci-theme-$WRT_THEME=y" >> ./.config
echo "CONFIG_PACKAGE_luci-app-$WRT_THEME-config=y" >> ./.config

#引入私有扩展配置
if [ -f "$GITHUB_WORKSPACE/Config/PRIVATE.txt" ]; then
	echo "Applying private configurations from PRIVATE.txt..."
	cat $GITHUB_WORKSPACE/Config/PRIVATE.txt >> ./.config
fi

#手动调整的插件
if [ -n "$WRT_PACKAGE" ]; then
	echo -e "$WRT_PACKAGE" >> ./.config
fi

#高通平台调整
DTS_PATH="./target/linux/qualcommax/dts/"
if [[ "${WRT_TARGET^^}" == *"QUALCOMMAX"* ]]; then
	#无WIFI配置调整Q6大小
	if [[ "$WRT_WIFI" == "WIFI-NO" ]]; then
		find $DTS_PATH -type f ! -iname '*nowifi*' -exec sed -i 's/ipq\(6018\|8074\).dtsi/ipq\1-nowifi.dtsi/g' {} +
		echo "qualcommax set up nowifi successfully!"
	fi
fi
