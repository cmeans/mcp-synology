"""Which certificate a connection to the NAS trusts (#577).

Three ways, set in ``connection``:

- ``verify_ssl: true`` (the default): the CAs httpx trusts (certifi's, or ``SSL_CERT_FILE``
  / ``SSL_CERT_DIR`` when set), and the host name checked against the certificate.
- ``tls_ca_file``: the same check, against the CAs in that file instead (a private CA).
- ``tls_fingerprint``: exactly one certificate, the one whose SHA-256 (of its DER bytes) this
  is, and no other check: DSM's own certificate is self-signed and names only ``synology``,
  so neither a CA nor the host name could verify it. ``setup`` writes it after showing the
  certificate (trust on first use, as SSH's ``known_hosts`` does).

DSM replaces its own certificate, its key and the Synology CA about two weeks before the
certificate expires, a year after it was made (its weekly ``synorenewdefaultcert`` job,
seen on vdsm). A pinned certificate that changed is refused with both fingerprints
(``CertificateChanged``), and the user decides: a renewal they expect, or a machine
pretending to be the NAS.
"""

from __future__ import annotations

import hashlib
import os
import re
import socket
import ssl
from dataclasses import dataclass

import httpx

from mcp_synology.core.errors import CHECK_COMMAND

_HEX = re.compile(r"[0-9a-f]{64}")


def nas_fingerprint_command(port: int | None) -> str:
    """The command that shows, on the NAS (over SSH, no sudo), the fingerprint of the
    certificate DSM serves on ``port``, to compare with what this machine sees: what DSM
    actually serves there, whichever certificate it's assigned (seen on vdsm, DSM 7.1 to
    7.4.1)."""
    return (
        f"openssl s_client -connect localhost:{port or 5001} </dev/null 2>/dev/null "
        "| openssl x509 -noout -fingerprint -sha256"
    )


_SEPARATORS = re.compile(r"[\s:]")


def fingerprint_problem(value: str) -> str | None:
    """Why ``value`` isn't a SHA-256 fingerprint, or None. Never quotes it."""
    if not _HEX.fullmatch(_SEPARATORS.sub("", value).lower()):
        return (
            "isn't a SHA-256 fingerprint: 64 hexadecimal digits, with or without colons "
            "between pairs (as setup writes it)."
        )
    return None


def normalized(value: str) -> str:
    """A fingerprint as 64 lowercase hex digits."""
    return _SEPARATORS.sub("", value).lower()


def shown(fingerprint: str) -> str:
    """A fingerprint as openssl and browsers write it: uppercase pairs with colons."""
    hex_digits = normalized(fingerprint).upper()
    return ":".join(hex_digits[i : i + 2] for i in range(0, len(hex_digits), 2))


def fingerprint_of(der: bytes) -> str:
    """The SHA-256 fingerprint of a certificate's DER bytes, as 64 lowercase hex digits."""
    return hashlib.sha256(der).hexdigest()


class CertificateChanged(ssl.SSLCertVerificationError):
    """The NAS presented a certificate other than the one ``tls_fingerprint`` trusts."""

    def __init__(self, expected: str, presented: str) -> None:
        self.expected = normalized(expected)
        self.presented = presented
        self.message = (
            f"the certificate's SHA-256 is {shown(presented)}, not the trusted {shown(expected)}"
        )
        super().__init__(self.message)

    def __str__(self) -> str:
        # SSLError's own __str__ shows its args as a tuple when strerror isn't set.
        return self.message


def _check_pin(expected: str, der: bytes | None) -> None:
    presented = fingerprint_of(der or b"")
    if presented != expected:
        raise CertificateChanged(expected, presented)


def ssl_context(
    *, verify_ssl: bool, fingerprint: str | None = None, ca_file: str | None = None
) -> ssl.SSLContext | bool:
    """What httpx's ``verify`` takes for these settings.

    A pinned context turns the CA and host-name checks off and compares the certificate's
    fingerprint right after the handshake, before any byte of a request is sent: its
    ``SSLObject`` (httpx's async transport, through anyio) and its ``SSLSocket`` (a plain
    socket, as ``probe_certificate``) both do (``SSLContext.sslobject_class`` and
    ``sslsocket_class``, documented since Python 3.7).
    """
    if fingerprint is not None:
        expected = normalized(fingerprint)

        class PinnedObject(ssl.SSLObject):
            def do_handshake(self) -> None:
                super().do_handshake()
                _check_pin(expected, self.getpeercert(binary_form=True))

        class PinnedSocket(ssl.SSLSocket):
            def do_handshake(self, block: bool = False) -> None:
                super().do_handshake(block)
                _check_pin(expected, self.getpeercert(binary_form=True))

        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.sslobject_class = PinnedObject
        context.sslsocket_class = PinnedSocket
        return context
    if ca_file is not None:
        return ssl.create_default_context(cafile=ca_file)
    return verify_ssl


def ca_file_problem(ca_file: str) -> str | None:
    """Why a CA file can't be used, or None. Only a regular file is read: a named pipe would
    wait for a writer, a device could read forever. The file's text is never quoted."""
    try:
        if not os.path.isfile(ca_file):
            return "isn't a file: give a PEM file of the CA certificates to trust."
        ssl.create_default_context(cafile=ca_file)
    except ssl.SSLError:
        return (
            "has no CA certificate this machine can read "
            "(it takes PEM: -----BEGIN CERTIFICATE-----)."
        )
    except OSError as e:
        return f"can't be read ({e.strerror or type(e).__name__})."
    return None


def tls_failure(exc: BaseException) -> ssl.SSLCertVerificationError | None:
    """The certificate failure in ``exc``'s chain (httpx wraps it twice), or None."""
    cause: BaseException | None = exc
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:  # chains can loop
        seen.add(id(cause))
        if isinstance(cause, ssl.SSLCertVerificationError):
            return cause
        # httpcore re-raises the ssl error's args in its own ConnectError.
        for arg in getattr(cause, "args", ()):
            if isinstance(arg, ssl.SSLCertVerificationError):
                return arg
        cause = cause.__cause__ or cause.__context__
    return None


def failure_advice(
    host: str | None,
    failure: ssl.SSLCertVerificationError,
    *,
    port: int | None = None,
    presented: str | None = None,
) -> str:
    """What a certificate failure means and what to do, one paragraph (check, setup, serve).
    ``host`` is None where the caller doesn't know it (an error after connecting);
    ``presented`` is the fingerprint of the certificate that failed, when the caller read it
    (``check`` and ``setup -c`` do)."""
    nas = f"The NAS at {host}" if host else "The NAS"
    command = nas_fingerprint_command(port)
    if isinstance(failure, CertificateChanged):
        return (
            f"{nas} presented a different certificate from the one this config "
            f"trusts (connection.tls_fingerprint): {failure}. DSM replaces its own certificate "
            "every year, about two weeks before it expires, and installing a certificate in "
            "DSM changes it too. If you expect that, compare the new fingerprint with the "
            f"NAS's own, over SSH (`{command}`), and if they match put it in "
            "connection.tls_fingerprint. If you don't expect it, something may be pretending "
            "to be the NAS: don't."
        )
    if presented is not None:
        trust = (
            f"Its SHA-256 fingerprint is {shown(presented)}: compare it with the NAS's own, over "
            f"SSH (`{command}`), and if they match set connection.tls_fingerprint to it"
        )
    else:
        trust = (
            f"{CHECK_COMMAND} shows its fingerprint, to compare with the NAS's own and put in "
            "connection.tls_fingerprint"
        )
    return (
        f"TLS certificate verification failed{f' for {host}' if host else ''}: {failure}. "
        f"DSM's own certificate is self-signed. {trust}; or set connection.tls_ca_file to your "
        "own CA, or install a trusted certificate in DSM."
    )


@dataclass(frozen=True)
class Probe:
    """What ``probe_certificate`` found: whether the certificate verifies as ``verify_ssl:
    true`` would check it (httpx's CAs and this host name), why not, whether a trusted CA
    signed it all the same (only the host name failed), and its fingerprint."""

    verified: bool
    fingerprint: str
    reason: str = ""
    other_name: bool = False


def probe_certificate(host: str, port: int, timeout: float) -> Probe:
    """Connect to ``host:port`` and read its certificate, for ``setup`` and ``check`` to show.

    First verified as the client would (httpx's own context: the same CAs, ``SSL_CERT_FILE``
    included); when that fails on the certificate, again without the host-name check, to tell
    a certificate a trusted CA signed for another name from one no CA signed; then, if
    needed, unverified, to read the certificate that failed. The host is encoded as httpx
    sends it (IDNA 2008, brackets off an IPv6 address), so the certificate read is the one
    the client gets. Sends nothing but the handshake. Raises ``OSError`` (``ssl.SSLError``
    included) when no TLS connection could be made.
    """
    server_name = httpx.URL(f"https://{host}/").raw_host.decode("ascii")

    def handshake(context: ssl.SSLContext) -> str:
        with (
            socket.create_connection((server_name, port), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=server_name) as tls,
        ):
            return fingerprint_of(tls.getpeercert(binary_form=True) or b"")

    try:
        return Probe(True, handshake(httpx.create_ssl_context()))
    except ssl.SSLCertVerificationError as e:
        reason = e.verify_message or e.reason or str(e)
    chain_only = httpx.create_ssl_context()
    chain_only.check_hostname = False
    try:
        return Probe(False, handshake(chain_only), reason, other_name=True)
    except ssl.SSLCertVerificationError:
        pass
    unverified = ssl.create_default_context()
    unverified.check_hostname = False
    unverified.verify_mode = ssl.CERT_NONE
    return Probe(False, handshake(unverified), reason)
