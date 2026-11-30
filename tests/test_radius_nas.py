"""radius-nas: generation, validation and shell-safety gates.

The important property in this file is not that the script looks right — the
Rust golden asserts byte-for-byte parity for that. What is tested here is that
every value which reaches a single-quoted `uci` assignment has been gated
first: a quote-bearing secret would close the quote and run arbitrary shell on
the router. That is the failure `ap-nostr-id` already learned, and the reason
each field carries a charset check rather than relying on `sh_quote` alone
(`_build_radius_nas_ops` interpolates directly, matching the Rust twin).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from shell_safe import ValidationError  # noqa: E402
from use_cases import registry  # noqa: E402


def _uc():
    uc = registry().get("radius-nas")
    assert uc is not None, "radius-nas not registered"
    return uc


def _gen(**over):
    params = {
        "auth_server": "tollgate.example.com",
        "auth_port": 1812,
        "auth_secret": "PLACEHOLDER-AUTH-SECRET",
    }
    params.update(over)
    return _uc().build_configure(params)


# -- registration ---------------------------------------------------------------


def test_registered_with_eap_package_swap():
    uc = _uc()
    assert "wpad-mbedtls" in uc.packages
    # The stock wpad cannot do 802.1X; the swap must be declared so the
    # package phase removes it rather than leaving two providers installed.
    assert "wpad-basic-mbedtls" in uc.packages_remove


def test_declares_wifi_capability():
    assert "wifi" in _uc().requires_capabilities


def test_is_not_claimed_as_tested():
    # EAP negotiation has not been proven on hardware. Claiming "tested" here
    # would be the fabrication the project rules forbid.
    assert _uc().test_status == "untested"


# -- generation -----------------------------------------------------------------


def test_sets_ieee8021x_and_all_six_keys():
    out = _gen()
    for expected in (
        "wireless.$_s.ieee8021x='1'",
        "wireless.$_s.auth_server='tollgate.example.com'",
        "wireless.$_s.auth_port='1812'",
        "wireless.$_s.auth_secret='PLACEHOLDER-AUTH-SECRET'",
        "wireless.$_s.acct_server='tollgate.example.com'",
        "wireless.$_s.acct_port='1813'",
        "wireless.$_s.acct_secret='PLACEHOLDER-AUTH-SECRET'",
    ):
        assert expected in out, f"missing {expected}"


def test_accounting_defaults_to_auth_server():
    out = _gen()
    assert "acct_server='tollgate.example.com'" in out
    assert "acct_port='1813'" in out


def test_explicit_accounting_overrides_default():
    out = _gen(acct_server="acct.example.com", acct_port=1646, acct_secret="PLACEHOLDER-ACCT-SECRET")
    assert "acct_server='acct.example.com'" in out
    assert "acct_port='1646'" in out
    assert "acct_secret='PLACEHOLDER-ACCT-SECRET'" in out


def test_secrets_never_appear_in_the_status_line():
    out = _gen(auth_secret="VERYSECRETVALUE99")
    status = [ln for ln in out.splitlines() if ln.startswith("echo ")]
    assert status, "expected a status echo line"
    for line in status:
        assert "VERYSECRETVALUE99" not in line, "shared secret leaked into the echo output"


def test_ssid_only_set_when_provided():
    assert "ssid=" not in _gen()
    assert "wireless.$_s.ssid='MyAP'" in _gen(ssid="MyAP")


def test_commits_wireless_and_reloads():
    out = _gen()
    assert "uci commit wireless" in out
    assert "network reload" in out


# -- validation: shell-safety gates ---------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "s3cret'value",          # closes the single quote
        's3cret"value',
        "s3cret value",          # whitespace
        "s3cret;reboot",         # command separator
        "s3cret$(reboot)",       # substitution
        "s3cret`reboot`",
        "short",                 # < 8 chars
        "a" * 129,               # > 128 chars
        "s3cret\nvalue",
    ],
)
def test_rejects_unsafe_auth_secret(bad):
    with pytest.raises(ValidationError):
        _gen(auth_secret=bad)


@pytest.mark.parametrize(
    "bad",
    [
        "host;reboot",
        "host'x",
        "host name",
        "-leadingdash",
        "trailing-",
        "host$(id)",
        "",
    ],
)
def test_rejects_unsafe_auth_server(bad):
    with pytest.raises(ValidationError):
        _gen(auth_server=bad)


@pytest.mark.parametrize("bad", [0, 70000, -1, "notaport", "1812;id"])
def test_rejects_bad_port(bad):
    with pytest.raises(ValidationError):
        _gen(auth_port=bad)


@pytest.mark.parametrize("bad", ["a" * 33, "ssid'x", "ssid`x`", "ssid$x"])
def test_rejects_unsafe_ssid(bad):
    with pytest.raises(ValidationError):
        _gen(ssid=bad)


def test_accepts_ipv4_and_ipv6_literals():
    assert "auth_server='192.0.2.10'" in _gen(auth_server="192.0.2.10")
    assert "auth_server='2001:db8::1'" in _gen(auth_server="2001:db8::1")


def test_accepts_full_secret_charset():
    secret = "Ab0._~+/=-xyz"
    assert f"auth_secret='{secret}'" in _gen(auth_secret=secret)


# -- agreement with tollgate-auth's ap-onboarding.txt shape ----------------------


def test_param_names_match_ap_onboarding_fields():
    """The two halves must compose without renaming.

    tollgate-auth's `init` emits these field names; if this preset invented
    different ones, an operator would have to translate by hand and get it
    wrong.
    """
    params = set(_uc().params)
    for name in (
        "auth_server",
        "auth_port",
        "auth_secret",
        "acct_server",
        "acct_port",
        "acct_secret",
    ):
        assert name in params, f"{name} must match the ap-onboarding.txt field name"
