"""radius-nas flow: reachable via the normal flow mechanism, and correct.

The flow exists so `radius-nas` is usable the same way every other preset is
(through `scripts/flows/`, not only by calling the use case directly). The
properties worth asserting are about *what it does not do*: a RADIUS NAS must
not install a local captive portal, because the authoritative gate is the
external RADIUS server and a second local gate would compete with it.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from flows import registry as flow_registry  # noqa: E402
from use_cases import registry as uc_registry  # noqa: E402


def _flow():
    flows = flow_registry()
    assert "radius-nas" in flows, "radius-nas flow not registered"
    return flows["radius-nas"]


def test_flow_registered():
    assert _flow().name == "radius-nas"


def test_flow_applies_ap_nostr_id_before_radius_nas():
    """nas_identifier should be set before the AP starts answering RADIUS."""
    kinds = [(s.kind, getattr(s, "use_case", None)) for s in _flow().steps]
    applies = [uc for kind, uc in kinds if kind == "apply_use_case"]
    assert applies == ["ap-nostr-id", "radius-nas"], applies


def test_flow_does_not_install_the_tollgate_backend():
    """A RADIUS NAS has no local payment gate.

    `gateway_base_steps()` would add the tollgate-wrt package and nodogsplash;
    for a NAS both are wrong, so the flow must not include them.
    """
    packages = [
        getattr(s, "package", None)
        for s in _flow().steps
        if s.kind in ("install_package", "install_repo_package")
    ]
    assert packages == [], f"NAS flow must not install local gate packages: {packages}"


def test_flow_still_flashes_and_connects_uplink():
    kinds = [s.kind for s in _flow().steps]
    assert "flash" in kinds, "flow must still flash the device"
    assert "wifi_sta" in kinds, "flow needs an uplink for package installs"


def test_flow_referenced_use_cases_exist():
    known = set(uc_registry())
    for step in _flow().steps:
        if step.kind == "apply_use_case":
            assert step.use_case in known, f"{step.use_case} is not a registered use case"


def test_flow_params_expose_the_ap_onboarding_fields():
    params = set(_flow().params)
    for name in ("auth_server", "auth_secret", "auth_port"):
        assert name in params, f"{name} must be a flow parameter"
