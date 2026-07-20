"""Auto-imported by Python's `site` module whenever this directory is on
PYTHONPATH — no explicit import needed, runs before any paramiko connection
is established.

Re-registers SHA-1 Diffie-Hellman key exchange into paramiko's Transport
class. paramiko 5.0.0 (the version this project's AWX execution pods use)
deleted the SHA-1 kex implementations entirely (kex_group1.py removed;
kex_gex.py's SHA-1 variant replaced by SHA-256-only) because SHA-1 is
deprecated. Two lab devices in this project (POC scope only) offer nothing
but SHA-1 kex, so the deleted implementations are vendored back in from
paramiko 3.4.0 (see vendor/legacy_kex_sha1.py) and wired back into the
running paramiko here.

This is a deliberate, scoped security trade-off, explicitly authorized —
see docs/superpowers/plans/2026-07-03-netbox-foundation.md for the decision
record. It only affects negotiation with hosts that refuse anything better;
connections to modern devices are unaffected (their kex offer never
includes these algorithms, so paramiko never selects them).
"""
try:
    from paramiko.transport import Transport

    from legacy_kex_sha1 import KexGroup1, KexGroup14SHA1, KexGexSHA1

    _legacy_kex_classes = {
        "diffie-hellman-group1-sha1": KexGroup1,
        "diffie-hellman-group14-sha1": KexGroup14SHA1,
        "diffie-hellman-group-exchange-sha1": KexGexSHA1,
    }
    Transport._kex_info.update(_legacy_kex_classes)
    Transport._preferred_kex = Transport._preferred_kex + tuple(
        name
        for name in _legacy_kex_classes
        if name not in Transport._preferred_kex
    )
except ImportError:
    pass  # paramiko (or the vendored module) not present in this interpreter
