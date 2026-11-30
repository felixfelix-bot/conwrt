"""radius-nas -- configure this AP as a RADIUS NAS (WPA2/WPA3-Enterprise).

The AP authenticates clients against an external RADIUS server (typically
`tollgate-auth`, which sells access for Cashu). This use case is the router
half: it replaces the stock `wpad-basic-mbedtls` with the EAP-capable
`wpad-mbedtls`, and writes the six `wifi-iface` RADIUS keys plus the
`ieee8021x` switch that actually turns 802.1X on.

`ap-nostr-id` already writes `nas_identifier` on the same sections, so the
two compose: run `ap-nostr-id` first so the AP can be told apart in the
RADIUS server's logs, then this preset to point the AP at the server.

The parameter names deliberately mirror the keys that
`tollgate-auth init` emits in `ap-onboarding.txt`, so an operator can paste
the generated block's values straight in without renaming anything.

Secrets are write-once per section and are never echoed back: the final
status line reports the server and ports only. Values land inside
single-quoted uci assignments, so every interpolation is charset-gated
(the `ap-nostr-id` lesson: a quote-bearing secret would close the quote and
run arbitrary shell on the router).
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any

from profile.ops import (
    BlankLine,
    Comment,
    Op,
    ServiceAction,
    ShellCommand,
    UciCommit,
    UciSet,
    render_shell,
)
from shell_safe import ValidationError

from . import ParamDef, UseCase, register

# A shared secret is opaque, but it is interpolated into a single-quoted
# shell word and into a uci value. Allow a conservative printable set:
# no quotes, no whitespace, no shell metacharacters.
_SECRET_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{8,128}$")

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$")

# The site bundle renders every preset with `{{name}}` tokens and substitutes
# them in the browser, so the preview path must be able to build a script from
# placeholders. Accept ONLY a whole-value placeholder: `{{x}};reboot` and
# `a'{{x}}` must still be rejected, so this cannot be used to smuggle a value
# past the gates below. Must stay in sync with `is_whole_placeholder` in
# crates/conwrt-core/src/plan/profiles.rs.
_PLACEHOLDER_RE = re.compile(r"^\{\{[A-Za-z_][A-Za-z0-9_]*\}\}$")


def _is_whole_placeholder(value: object) -> bool:
    return bool(_PLACEHOLDER_RE.match(str(value)))


def _validate_host(value: str, field: str) -> str:
    """Hostname or IP literal. Rejects anything with shell/uci metacharacters."""
    value = value.strip()
    if not value:
        raise ValidationError(f"{field} is required")
    if _is_whole_placeholder(value):
        return value
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        pass
    if not _HOSTNAME_RE.match(value):
        raise ValidationError(
            f"{field} must be a hostname or IP address "
            f"(letters, digits, dots and dashes only): got {value!r}"
        )
    if len(value) > 253:
        raise ValidationError(f"{field} is too long (max 253 characters)")
    return value


def _validate_port(value: Any, field: str) -> str:
    if _is_whole_placeholder(value):
        return str(value)
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a number, got {value!r}") from None
    if not 1 <= port <= 65535:
        raise ValidationError(f"{field} must be between 1 and 65535, got {port}")
    return str(port)


def _validate_secret(value: str, field: str) -> str:
    value = str(value)
    if not value:
        raise ValidationError(f"{field} is required")
    if _is_whole_placeholder(value):
        return value
    if not _SECRET_RE.match(value):
        raise ValidationError(
            f"{field} must be 8-128 characters of [A-Za-z0-9._~+/=-] — "
            "no quotes, spaces or shell metacharacters "
            "(it is written into a single-quoted uci assignment)"
        )
    return value


def _section(matchers: list[str]) -> list[str]:
    """Discover wifi-iface section names matching any matcher.

    Uses `uci show wireless | grep '=wifi-iface'` then filters by a substring
    of the section name. Kept as shell so it works on any OpenWrt release
    without assuming a particular default_* naming.
    """
    pattern = "|".join(matchers)
    return [
        "for _s in $(uci show wireless 2>/dev/null | grep '=wifi-iface'"
        " | cut -d. -f2 | cut -d= -f1); do",
        f"  case \"$_s\" in",
        f"    {pattern})",
        "      : ;;",
        "    *) continue ;;",
        "  esac",
        '  echo "$_s"',
        "done",
    ]


def _resolve_params(params: dict[str, Any]) -> dict[str, str]:
    auth_server = _validate_host(str(params.get("auth_server", "")), "auth_server")
    auth_port = _validate_port(params.get("auth_port", 1812), "auth_port")
    auth_secret = _validate_secret(str(params.get("auth_secret", "")), "auth_secret")

    # Accounting defaults to the auth server: an operator who does not care
    # about accounting should not have to repeat the host.
    acct_server = str(params.get("acct_server", "") or "").strip()
    acct_server = (
        _validate_host(acct_server, "acct_server") if acct_server else auth_server
    )
    acct_port = _validate_port(params.get("acct_port", 1813), "acct_port")
    acct_secret = str(params.get("acct_secret", "") or "").strip()
    acct_secret = (
        _validate_secret(acct_secret, "acct_secret") if acct_secret else auth_secret
    )

    ssid = str(params.get("ssid", "") or "").strip()
    if ssid:
        if _is_whole_placeholder(ssid):
            return {
                "auth_server": auth_server, "auth_port": auth_port,
                "auth_secret": auth_secret, "acct_server": acct_server,
                "acct_port": acct_port, "acct_secret": acct_secret, "ssid": ssid,
            }
        if len(ssid) > 32:
            raise ValidationError("ssid must be at most 32 characters")
        if any(c in ssid for c in "'\"\\`$\n\r\x00"):
            raise ValidationError(
                "ssid must not contain quotes, backslashes, backticks, '$' or control characters"
            )

    return {
        "auth_server": auth_server,
        "auth_port": auth_port,
        "auth_secret": auth_secret,
        "acct_server": acct_server,
        "acct_port": acct_port,
        "acct_secret": acct_secret,
        "ssid": ssid,
    }


def _build_radius_nas_ops(params: dict[str, Any]) -> list[Op]:
    r = _resolve_params(params)

    ops: list[Op] = [
        Comment(text="--- RADIUS NAS (WPA2/WPA3-Enterprise) ---"),
        Comment(
            text=(
                "Requires the EAP-capable wpad: the stock wpad-basic-mbedtls "
                "cannot do 802.1X. packages_remove handles this before the plan runs."
            )
        ),
        BlankLine(),
        Comment(text="--- Turn on 802.1X and point the AP at the RADIUS server ---"),
        ShellCommand(command="for _s in $(uci show wireless 2>/dev/null | grep '=wifi-iface'"
                             " | cut -d. -f2 | cut -d= -f1); do"),
        ShellCommand(command=f"  uci set wireless.$_s.encryption='wpa2+ccmp'"),
        ShellCommand(command=f"  uci set wireless.$_s.ieee8021x='1'"),
        ShellCommand(command=f"  uci set wireless.$_s.auth_server='{r['auth_server']}'"),
        ShellCommand(command=f"  uci set wireless.$_s.auth_port='{r['auth_port']}'"),
        ShellCommand(command=f"  uci set wireless.$_s.auth_secret='{r['auth_secret']}'"),
        ShellCommand(command=f"  uci set wireless.$_s.acct_server='{r['acct_server']}'"),
        ShellCommand(command=f"  uci set wireless.$_s.acct_port='{r['acct_port']}'"),
        ShellCommand(command=f"  uci set wireless.$_s.acct_secret='{r['acct_secret']}'"),
        ShellCommand(command=f"  uci set wireless.$_s.acct_interval='60'"),
        ShellCommand(command="done"),
        BlankLine(),
        UciCommit(config="wireless"),
        ServiceAction(name="network", action="reload"),
        ShellCommand(command="wifi reload 2>/dev/null || true"),
        BlankLine(),
        Comment(text="--- Status (never prints the shared secrets) ---"),
        ShellCommand(
            command=(
                f'echo "RADIUS NAS configured: auth={r["auth_server"]}:{r["auth_port"]}'
                f' acct={r["acct_server"]}:{r["acct_port"]}"'
            )
        ),
    ]

    if r["ssid"]:
        # Applied only when the operator asked for a rename; otherwise the
        # existing SSID is left alone.
        ops.insert(
            13,
            ShellCommand(command=f"  uci set wireless.$_s.ssid='{r['ssid']}'"),
        )

    return ops


def _verification_ops(params: dict[str, Any]) -> list[Op]:
    """Read back every key we set. `uci set` success is not evidence."""
    return [
        Comment(text="--- Verify (read back; uci set echo is not evidence) ---"),
        ShellCommand(
            command="for _s in $(uci show wireless 2>/dev/null | grep '=wifi-iface'"
            " | cut -d. -f2 | cut -d= -f1); do"
            ' echo "section=$_s"'
            ' four="$(uci -q get wireless.$_s.ieee8021x)"'
            ' asrv="$(uci -q get wireless.$_s.auth_server)"'
            ' ap="$(uci -q get wireless.$_s.auth_port)"'
            ' asec="$(uci -q get wireless.$_s.auth_secret)"'
            ' csrv="$(uci -q get wireless.$_s.acct_server)"'
            ' cp="$(uci -q get wireless.$_s.acct_port)"'
            ' csec="$(uci -q get wireless.$_s.acct_secret)"'
            ' [ "$four" = "1" ] && [ -n "$asrv" ] && [ -n "$ap" ]'
            ' && [ -n "$asec" ] && [ -n "$csrv" ] && [ -n "$cp" ] && [ -n "$csec" ]'
            ' && echo "OK: $_s" || echo "MISSING: $_s";'
            " done"
        ),
    ]


register(
    UseCase(
        name="radius-nas",
        description=(
            "Configure this access point as a RADIUS NAS: replace wpad-basic-mbedtls "
            "with the EAP-capable wpad-mbedtls, enable ieee8021x, and write the "
            "auth/acct server, port and secret for every wifi-iface. Pairs with "
            "tollgate-auth, whose `init` emits the matching ap-onboarding.txt."
        ),
        packages=["wpad-mbedtls"],
        packages_remove=["wpad-basic-mbedtls"],
        params={
            "auth_server": ParamDef(
                type=str,
                required=True,
                description="RADIUS authentication server hostname or IP (e.g. tollgate.example.com).",
            ),
            "auth_port": ParamDef(
                type=int,
                default=1812,
                description="RADIUS authentication port (default 1812).",
            ),
            "auth_secret": ParamDef(
                type=str,
                required=True,
                description="Shared secret for the auth server (8-128 chars, no quotes or spaces).",
            ),
            "acct_server": ParamDef(
                type=str,
                default="",
                description="RADIUS accounting server. Defaults to auth_server.",
            ),
            "acct_port": ParamDef(
                type=int,
                default=1813,
                description="RADIUS accounting port (default 1813).",
            ),
            "acct_secret": ParamDef(
                type=str,
                default="",
                description="Shared secret for the accounting server. Defaults to auth_secret.",
            ),
            "ssid": ParamDef(
                type=str,
                default="",
                description="Optional SSID to set on the configured interfaces. Empty leaves the current SSID.",
            ),
        },
        build_configure=lambda p: render_shell(_build_radius_nas_ops(p)),
        build_configure_ops=_build_radius_nas_ops,
        configure_via="ssh",
        requires_capabilities=["ethernet", "wifi"],
        # Requires physical hardware: 802.1X negotiation cannot be exercised
        # under QEMU without a wireless device. Set by Phase 4 evidence only.
        test_status="untested",
        tested_notes=(
            "Automated tests cover generation, validation and Rust parity. "
            "EAP negotiation against a live RADIUS server is NOT covered here "
            "and must be proven on physical hardware (eapol_test) before "
            "test_status changes."
        ),
    )
)
