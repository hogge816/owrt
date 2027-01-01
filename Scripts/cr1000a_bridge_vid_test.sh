#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# RTL9303 bridge-domain TX VID (0xd00 | sw << 5 | bridge) packet-capture test.
#
# Run on the router (send) and on every LAN host (capture) for design doc §6.1.
# The router side creates a temporary 802.1ad VLAN device on swport5, sends
# frames to a learned MAC (must reach only the target LAN port) and optionally
# to an unknown MAC (FDB miss must flood only to the bridge's LAN ports).
#
# Example:
#   # on each LAN host, start capture for 30 s:
#   ./cr1000a_bridge_vid_test.sh capture --iface eth0 --seconds 30 --out lan1.pcap
#   # on the router:
#   ./cr1000a_bridge_vid_test.sh send --target-ip 10.99.0.2 \
#       --target-mac 02:11:22:33:44:55 --flood
#
set -euo pipefail

fail() { printf 'cr1000a_bridge_vid_test: %s\n' "$*" >&2; exit 1; }

usage() {
	cat <<'EOF'
usage:
  cr1000a_bridge_vid_test.sh send [options]
      --parent IFACE      conduit device (default: swport5)
      --vid VID           shared TX VID (default: 3361 = 0xd21)
      --src-ip CIDR       router address on the test VLAN (default: 10.99.0.1/24)
      --target-ip IP      learned destination IP (default: 10.99.0.2)
      --target-mac MAC    learned destination MAC (required unless --no-hit)
      --count N           ping count per phase (default: 3)
      --flood             also send unknown-unicast frames
      --flood-ip IP       unknown destination IP (default: 10.99.0.254)
      --flood-mac MAC     unknown destination MAC (default: 02:00:00:00:00:99)
      --no-hit            skip the learned-MAC phase

  cr1000a_bridge_vid_test.sh capture [options]
      --iface IFACE       LAN host capture interface (required)
      --seconds N         capture duration (default: 30)
      --out FILE          pcap output (default: bridge-vid.pcap)
      --net CIDR          ICMP capture filter (default: 10.99.0.0/24)
EOF
}

require_root() { [[ ${EUID:-$(id -u)} -eq 0 ]] || fail 'must run as root'; }
require_cmd() { command -v "$1" >/dev/null 2>&1 || fail "missing command: $1"; }

is_mac() {
	[[ $1 =~ ^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$ ]]
}

cmd_send() {
	local parent=swport5 vid=3361 src_ip=10.99.0.1/24
	local target_ip=10.99.0.2 target_mac=
	local count=3 flood=false flood_ip=10.99.0.254 flood_mac=02:00:00:00:00:99
	local no_hit=false vlan_dev="t.d${vid}"

	while [[ $# -gt 0 ]]; do
		case "$1" in
		--parent) parent=$2; shift 2 ;;
		--vid) vid=$2; shift 2 ;;
		--src-ip) src_ip=$2; shift 2 ;;
		--target-ip) target_ip=$2; shift 2 ;;
		--target-mac) target_mac=$2; shift 2 ;;
		--count) count=$2; shift 2 ;;
		--flood) flood=true; shift ;;
		--flood-ip) flood_ip=$2; shift 2 ;;
		--flood-mac) flood_mac=$2; shift 2 ;;
		--no-hit) no_hit=true; shift ;;
		-h|--help) usage; exit 0 ;;
		*) fail "unknown send option: $1" ;;
		esac
	done

	require_root
	for c in ip ping dmesg; do require_cmd "$c"; done
	ip link show dev "$parent" >/dev/null 2>&1 || fail "missing parent interface: $parent"
	[[ $vid =~ ^[0-9]+$ ]] && (( vid >= 1 && vid <= 4094 )) || fail "invalid VID: $vid"
	if [[ $no_hit == false ]]; then
		[[ -n $target_mac ]] || fail '--target-mac is required (or pass --no-hit)'
		is_mac "$target_mac" || fail "invalid target MAC: $target_mac"
	fi
	if [[ $flood == true ]]; then
		is_mac "$flood_mac" || fail "invalid flood MAC: $flood_mac"
	fi

	dmesg | grep -E 'bridge TX VID' || printf '%s\n' \
		'warning: no "bridge TX VID" dmesg line (is patch 007 in this firmware?)' >&2

	cleanup() {
		ip link del dev "$vlan_dev" 2>/dev/null || true
	}
	trap cleanup EXIT

	ip link add link "$parent" name "$vlan_dev" type vlan proto 802.1ad id "$vid"
	ip link set "$vlan_dev" up
	ip addr add "$src_ip" dev "$vlan_dev" 2>/dev/null || true

	if [[ $no_hit == false ]]; then
		if bridge fdb show 2>/dev/null | grep -qi "$target_mac"; then
			printf 'FDB hit phase: %s -> %s (%d frames)\n' "$target_ip" "$target_mac" "$count"
		else
			printf 'warning: %s not in Linux bridge FDB; traffic may hit the flood path\n' \
				"$target_mac" >&2
		fi
		ip neigh replace "$target_ip" lladdr "$target_mac" dev "$vlan_dev" nud permanent
		ping -c "$count" -W 1 -I "$vlan_dev" "$target_ip" >/dev/null || true
	fi

	if [[ $flood == true ]]; then
		printf 'FDB miss phase: %s -> %s (%d frames)\n' "$flood_ip" "$flood_mac" "$count"
		ip neigh replace "$flood_ip" lladdr "$flood_mac" dev "$vlan_dev" nud permanent
		ping -c "$count" -W 1 -I "$vlan_dev" "$flood_ip" >/dev/null || true
	fi

	printf 'sent; removing %s\n' "$vlan_dev"
}

cmd_capture() {
	local iface= seconds=30 out=bridge-vid.pcap net=10.99.0.0/24

	while [[ $# -gt 0 ]]; do
		case "$1" in
		--iface) iface=$2; shift 2 ;;
		--seconds) seconds=$2; shift 2 ;;
		--out) out=$2; shift 2 ;;
		--net) net=$2; shift 2 ;;
		-h|--help) usage; exit 0 ;;
		*) fail "unknown capture option: $1" ;;
		esac
	done

	require_root
	require_cmd tcpdump
	[[ -n $iface ]] || fail '--iface is required'
	[[ $seconds =~ ^[0-9]+$ ]] || fail "invalid seconds: $seconds"

	printf 'capturing on %s for %ss -> %s\n' "$iface" "$seconds" "$out"
	# Promiscuous mode is the tcpdump default, so flooded frames addressed to
	# another LAN host are visible here as well.
	timeout --foreground "${seconds}s" tcpdump -i "$iface" -nn -e -s 0 \
		-w "$out" "icmp and net $net" 2>/dev/null || true

	local seen
	seen=$(tcpdump -nn -e -r "$out" 2>/dev/null | wc -l | tr -d ' ')
	printf 'captured %s ICMP frame(s) on %s\n' "$seen" "$iface"
	printf 'expected: learned-MAC phase only on target host; flood phase on all bridge LAN ports\n'
}

[[ $# -ge 1 ]] || { usage; exit 1; }
case "$1" in
send) shift; cmd_send "$@" ;;
capture) shift; cmd_capture "$@" ;;
-h|--help) usage ;;
*) usage; exit 1 ;;
esac
