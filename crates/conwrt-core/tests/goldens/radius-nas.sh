# golden: conwrt 1.x output of scripts/use_cases/radius_nas.py build_configure — regenerate with the command in tests/use_case_goldens.rs
# --- RADIUS NAS (WPA2/WPA3-Enterprise) ---
# Requires the EAP-capable wpad: the stock wpad-basic-mbedtls cannot do 802.1X. packages_remove handles this before the plan runs.

# --- Turn on 802.1X and point the AP at the RADIUS server ---
for _s in $(uci show wireless 2>/dev/null | grep '=wifi-iface' | cut -d. -f2 | cut -d= -f1); do
  uci set wireless.$_s.encryption='wpa2+ccmp'
  uci set wireless.$_s.ieee8021x='1'
  uci set wireless.$_s.auth_server='tollgate.example.com'
  uci set wireless.$_s.auth_port='1812'
  uci set wireless.$_s.auth_secret='PLACEHOLDER-AUTH-SECRET'
  uci set wireless.$_s.acct_server='tollgate.example.com'
  uci set wireless.$_s.acct_port='1813'
  uci set wireless.$_s.acct_secret='PLACEHOLDER-AUTH-SECRET'
  uci set wireless.$_s.acct_interval='60'
done

uci commit wireless
/etc/init.d/network reload
wifi reload 2>/dev/null || true

# --- Status (never prints the shared secrets) ---
echo "RADIUS NAS configured: auth=tollgate.example.com:1812 acct=tollgate.example.com:1813"