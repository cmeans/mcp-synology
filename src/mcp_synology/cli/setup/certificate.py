"""Which certificate an HTTPS config trusts."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

import click

from mcp_synology.cli.output import say

if TYPE_CHECKING:
    from mcp_synology.core.tls import Probe


def _choose_certificate_trust(host: str, port: int, conn: dict[str, Any]) -> None:
    """Which certificate an HTTPS config trusts (#577): verification stays on when the NAS's
    certificate verifies; otherwise the certificate is shown and, by default, pinned
    (`connection.tls_fingerprint`), with a CA file or no verification as the other answers.
    Only the TLS handshake is sent: nothing of the credentials, asked for later."""
    from mcp_synology.core.display import shown_local
    from mcp_synology.core.tls import ca_file_problem, nas_fingerprint_command, shown

    say("  Checking the NAS's certificate...")
    try:
        probe = _probe_certificate(host, port)
    except OSError as e:
        reason = e.strerror or str(e) or type(e).__name__
        say(
            f"  Couldn't read its certificate ({type(e).__name__}: {reason}). Verification "
            "stays on; the login test below shows what's wrong.",
            fg="yellow",
        )
        return
    if probe.verified:
        say("  It verifies with this machine's trusted certificates: verification stays on.")
        return
    if probe.other_name:
        # Signed by a CA this machine trusts, for another name: the name is what's wrong.
        say(
            f"  It doesn't verify ({probe.reason}): a CA this machine trusts signed it, but "
            f"not for {host}.\n"
            "  Connecting by a name the certificate holds keeps standard verification: run "
            "setup again with that name.\n"
            f"  Its SHA-256 fingerprint is\n    {shown(probe.fingerprint)}\n"
            "  To be sure it's your NAS's, compare it with what the NAS gives over SSH:\n"
            f"    {nas_fingerprint_command(port)}\n"
            "  Trusting it pins exactly this certificate, and the connection stops each time "
            "it's renewed,\n  with both fingerprints, for you to check and update "
            "connection.tls_fingerprint."
        )
    elif not probe.self_signed:
        say(
            f"  It doesn't verify ({probe.reason}).\n"
            f"  Its SHA-256 fingerprint is\n    {shown(probe.fingerprint)}\n"
            "  To be sure it's your NAS's, compare it with what the NAS gives over SSH:\n"
            f"    {nas_fingerprint_command(port)}\n"
            "  Trusting it pins exactly this certificate, and the connection stops whenever "
            "it changes,\n  with both fingerprints, for you to check and update "
            "connection.tls_fingerprint."
        )
    else:
        say(
            f"  It doesn't verify ({probe.reason}): expected for DSM's own certificate, which "
            "is self-signed.\n"
            f"  Its SHA-256 fingerprint is\n    {shown(probe.fingerprint)}\n"
            "  To be sure it's your NAS's, compare it with what the NAS gives over SSH:\n"
            f"    {nas_fingerprint_command(port)}\n"
            "  Trusting it pins exactly this certificate. DSM replaces its own certificate "
            "every year; the connection then\n  stops with both fingerprints, for you to "
            "check and update connection.tls_fingerprint."
        )
    while True:
        if click.confirm("Trust this certificate?", default=True):
            conn["tls_fingerprint"] = shown(probe.fingerprint)
            return
        ca_file = click.prompt(
            "CA certificate file to verify it with (leave blank for none)",
            default="",
            show_default=False,
        ).strip()
        if ca_file:
            # Absolute: the config is written elsewhere, and a relative path is read from its
            # folder (#553).
            path = os.path.abspath(os.path.expanduser(ca_file))
            if problem := ca_file_problem(path):
                say(f"  {shown_local(path)} {problem}", fg="yellow")
                continue
            conn["tls_ca_file"] = path
            return
        if click.confirm(
            "Turn certificate verification off? A machine pretending to be the NAS would get "
            "your password.",
            default=False,
        ):
            conn["verify_ssl"] = False
            return


def _probe_certificate(host: str, port: int) -> Probe:
    """The NAS's certificate, as `core.tls.probe_certificate` reads it. Unit tests replace
    this (tests/conftest.py), so no test reaches the network."""
    from mcp_synology.core.tls import probe_certificate

    return probe_certificate(host, port, timeout=10)
