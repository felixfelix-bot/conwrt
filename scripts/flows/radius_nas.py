"""radius-nas — turn this AP into a WPA2/WPA3-Enterprise RADIUS NAS.

Flashes stock OpenWrt, gives the AP a Nostr identity so it can be told apart in
the RADIUS server's logs, then points it at an external RADIUS server
(typically ``tollgate-auth``, which sells access for Cashu).

Order matters: ``ap-nostr-id`` runs first because it writes ``nas_identifier``
on the same ``wifi-iface`` sections that ``radius-nas`` then configures. Both
writes are independent (different uci keys), so the ordering is about the AP
being identifiable from its first authentication request rather than about a
data dependency.

This flow is deliberately not a captive portal. RADIUS's whole point is that the
gate lives on an *external* server and any WPA2-Enterprise AP can be a NAS; if
you want the payment gate running on the router itself, use the ``tollgate``
flow instead.
"""
from __future__ import annotations

from use_cases import ParamDef

from . import Flow, Step, register
from ._gateway import gateway_base_steps, lan_finalize_step

def _nas_base_steps() -> list[Step]:
    """flash + upstream uplink only.

    `gateway_base_steps()` also installs the tollgate payment backend and
    nodogsplash, which a RADIUS NAS must NOT have: the authoritative gate is the
    external RADIUS server, and installing a local captive portal would put a
    second, competing gate on the same network.
    """
    return gateway_base_steps()[:2]

register(Flow(
    name="radius-nas",
    description=(
        "Configure this access point as a RADIUS NAS: WPA2/WPA3-Enterprise with "
        "an external auth/acct server. Gives the AP a Nostr identity first "
        "(nas_identifier), then points it at the server. Use 'tollgate' instead "
        "if you want the payment gate running on the router itself."
    ),
    params={
        **{
            k: v
            for k, v in {
                "auth_server": ParamDef(
                    type=str,
                    required=True,
                    allow_empty=False,
                    description=(
                        "RADIUS authentication server hostname or IP. "
                        "tollgate-auth prints this (and the secret) in its "
                        "ap-onboarding.txt after `tollgate-auth init`."
                    ),
                ),
                "auth_port": ParamDef(
                    type=int, default=1812,
                    description="RADIUS authentication port (default 1812).",
                ),
                "auth_secret": ParamDef(
                    type=str, required=True, allow_empty=False,
                    description=(
                        "Shared secret for the auth server (8-128 chars, "
                        "no quotes, spaces or shell metacharacters)."
                    ),
                ),
                "acct_server": ParamDef(
                    type=str, default="", allow_empty=True,
                    description="RADIUS accounting server. Empty reuses auth_server.",
                ),
                "acct_port": ParamDef(
                    type=int, default=1813,
                    description="RADIUS accounting port (default 1813).",
                ),
                "acct_secret": ParamDef(
                    type=str, default="", allow_empty=True,
                    description="Accounting shared secret. Empty reuses auth_secret.",
                ),
                "ssid": ParamDef(
                    type=str, default="", allow_empty=True,
                    description=(
                        "Optional SSID for the enterprise network. Empty keeps "
                        "the current SSID."
                    ),
                ),
            }.items()
        },
        # The gateway base steps still need an upstream uplink to bring the
        # device onto the network we manage it from.
        "upstream_ssid": ParamDef(
            type=str, required=False, allow_empty=True,
            description="Upstream WiFi SSID the router joins for internet (optional).",
        ),
        "upstream_key": ParamDef(
            type=str, required=False, allow_empty=True,
            description="Upstream WiFi password (optional).",
        ),
        "lan_ip": ParamDef(
            type=str, required=False, allow_empty=True,
            description="Optional CGNAT LAN address for this device.",
        ),
    },
    steps=_nas_base_steps() + [
        Step(
            kind="apply_use_case",
            title="Give the AP a Nostr identity",
            detail=(
                "Generates a keypair per AP and writes the npub as hostapd "
                "nas_identifier, so this AP is distinguishable in the RADIUS "
                "server's logs. Uses the existing ap-nostr-id preset."
            ),
            use_case="ap-nostr-id",
            use_case_params={},
        ),
        Step(
            kind="apply_use_case",
            title="Point the AP at the RADIUS server",
            detail=(
                "Swaps wpad-basic-mbedtls for the EAP-capable wpad-mbedtls, "
                "enables ieee8021x, and writes the auth/acct server, port and "
                "secret. Values come from tollgate-auth's ap-onboarding.txt."
            ),
            use_case="radius-nas",
            # `_apply_use_case_ops` reads ONLY use_case_params; it never sees the
            # flow-level params. The site bundle therefore renders these values
            # literally and substitutes `{{name}}` tokens in the browser, which is
            # the convention `_placeholder_params` already establishes.
            use_case_params={
                "auth_server": "{{auth_server}}",
                "auth_port": "{{auth_port}}",
                "auth_secret": "{{auth_secret}}",
                "acct_server": "{{acct_server}}",
                "acct_port": "{{acct_port}}",
                "acct_secret": "{{acct_secret}}",
                "ssid": "{{ssid}}",
            },
        ),
        lan_finalize_step(),
    ],
))
