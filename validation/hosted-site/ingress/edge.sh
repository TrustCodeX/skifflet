#!/bin/bash
# Disposable, offline-at-boot guest. Run before exposing the virtual link.
set -euo pipefail
iface=$1
test "$(cat "/sys/class/net/$iface/operstate")" != up
test -z "$(ip route show default)"
ip netns add site91
ip link set "$iface" netns site91
ip -n site91 link set lo up
ip netns exec site91 nft -f - <<'NFT'
table inet site91 {
    set edges {
        type ipv4_addr
        elements = { 198.41.192.167, 198.41.192.67, 198.41.192.57,
          198.41.192.107, 198.41.192.27, 198.41.192.7, 198.41.192.227,
          198.41.192.47, 198.41.192.37, 198.41.192.77,
          198.41.200.13, 198.41.200.193, 198.41.200.33, 198.41.200.233,
          198.41.200.53, 198.41.200.63, 198.41.200.113, 198.41.200.73,
          198.41.200.43, 198.41.200.23 }
    }
    chain incoming {
        type filter hook input priority 0; policy drop;
        iifname "lo" accept
        ct state established accept
    }
    chain forwarding {
        type filter hook forward priority 0; policy drop;
    }
    chain outgoing {
        type filter hook output priority 0; policy drop;
        oifname "lo" accept
        meta skuid 62091 ip daddr @edges tcp dport 7844 accept
        meta skuid 62091 ip daddr 10.0.2.3 udp dport 53 accept
        meta skuid 62091 ip daddr 10.0.2.3 tcp dport 53 accept
    }
}
NFT
ip -n site91 addr add 10.0.2.15/24 dev "$iface"
ip -n site91 link set "$iface" up
ip -n site91 route add default via 10.0.2.2
test -z "$(ip route show default)"
install -d -m0755 /run/site91
install -d -m0755 /opt/site91
install -m0555 gw91 cloudflared91 /opt/site91/
printf 'nameserver 10.0.2.3\noptions timeout:2 attempts:2\n' >/run/site91/resolv.conf
chmod 0444 /run/site91/resolv.conf
