"""Which certificate a connection to the NAS trusts (#577).

Three ways, set in ``connection``:

- ``verify_ssl: true`` (the default): the CAs httpx trusts (certifi's, or ``SSL_CERT_FILE``
  / ``SSL_CERT_DIR`` when set), and the host name checked against the certificate.
- ``tls_ca_file``: the same check, against the CAs in that file instead (a private CA).
- ``tls_fingerprint``: exactly one certificate, the one whose SHA-256 (of its DER bytes) this
  is, and no other check: DSM's own certificate is signed by a CA the NAS makes for itself
  (the Synology CA), which it doesn't send, and names only ``synology``, so neither a CA nor
  the host name could verify it (#895). ``setup`` writes it after showing the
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
# What openssl prints before the digits (`sha256 Fingerprint=AB:…`, `SHA256 Fingerprint=`).
_PREFIX = re.compile(r"^\s*(?:sha-?256\s*)?fingerprint\s*=", re.IGNORECASE)


def fingerprint_problem(value: str) -> str | None:
    """Why ``value`` isn't a SHA-256 fingerprint, or None. Never quotes it."""
    if not _HEX.fullmatch(normalized(value)):
        return (
            "isn't a SHA-256 fingerprint: 64 hexadecimal digits, with or without colons "
            "between pairs (as setup writes it)."
        )
    return None


def normalized(value: str) -> str:
    """A fingerprint as 64 lowercase hex digits, openssl's own line taken as it prints it."""
    return _SEPARATORS.sub("", _PREFIX.sub("", value)).lower()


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
        # (errno, strerror): anyio reads strerror, and None there breaks its own checks.
        super().__init__(1, self.message)

    def __str__(self) -> str:
        # SSLError's own __str__ shows its args as a tuple when strerror isn't set.
        return self.message


class NotSignedByCaFile(ssl.SSLCertVerificationError):
    """A certificate the CAs in ``tls_ca_file`` didn't verify. The user chose their own CA,
    so the advice isn't the one for a certificate the default CAs refused (QA r1 on #887).
    Raised by the CA-file context's handshake in place of OpenSSL's own error, which is its
    cause; it keeps that error's verify code and text."""

    def __init__(self, failure: ssl.SSLCertVerificationError) -> None:
        self.verify_code = failure.verify_code
        self.verify_message = failure.verify_message
        self.message = str(failure)
        # (errno, strerror): anyio reads strerror, as for CertificateChanged.
        super().__init__(1, self.message)

    def __str__(self) -> str:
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
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.sslobject_class = PinnedObject
        context.sslsocket_class = PinnedSocket
        return context
    if ca_file is not None:

        class CaFileObject(ssl.SSLObject):
            def do_handshake(self) -> None:
                try:
                    super().do_handshake()
                except ssl.SSLCertVerificationError as failure:
                    raise NotSignedByCaFile(failure) from failure

        class CaFileSocket(ssl.SSLSocket):
            def do_handshake(self, block: bool = False) -> None:
                try:
                    super().do_handshake(block)
                except ssl.SSLCertVerificationError as failure:
                    raise NotSignedByCaFile(failure) from failure

        # Only the file's CAs: with a cafile, create_default_context loads no others.
        context = ssl.create_default_context(cafile=ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        # A file holding an intermediate CA, not its root, is trusted as it is: Python 3.13+
        # sets this by default; 3.11 and 3.12 would refuse it (code 2, pre-QA r9 on #887).
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        context.sslobject_class = CaFileObject
        context.sslsocket_class = CaFileSocket
        return context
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


def _in_chain(exc: BaseException, kind: type[BaseException]) -> BaseException | None:
    """The first ``kind`` in ``exc``'s chain, its args included (httpcore re-raises an ssl
    error's args in its own ConnectError), or None. Chains can loop.

    Only ``__cause__`` (httpx and httpcore chain with ``raise … from``), never
    ``__context__``: a probe run while a certificate failure is being handled (``check``)
    would otherwise find that outer failure in every one of its own errors."""
    cause: BaseException | None = exc
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, kind):
            return cause
        for arg in getattr(cause, "args", ()):
            if isinstance(arg, kind):
                return arg
        cause = cause.__cause__
    return None


def tls_failure(exc: BaseException) -> ssl.SSLCertVerificationError | None:
    """The certificate failure in ``exc``'s chain (httpx wraps it twice), or None."""
    found = _in_chain(exc, ssl.SSLCertVerificationError)
    return found if isinstance(found, ssl.SSLCertVerificationError) else None


# OpenSSL's verify codes (X509_V_ERR_*) DSM's own certificate gives: no local issuer (20), as
# the NAS doesn't send the CA it makes for itself (vdsm, #895), or self-signed (18, 19).
_ISSUER_NOT_SENT = 20
_DSM_OWN = frozenset({18, 19, _ISSUER_NOT_SENT})


def dsm_own_note(code: int | None) -> str:
    """Why DSM's own certificate fails this way, for a verify code in ``_DSM_OWN``; a hint,
    never a verdict: anyone's certificate can fail the same way."""
    if code != _ISSUER_NOT_SENT:
        return "expected for DSM's own certificate, which no machine trusts"
    # Pre-QA r1 on #895: a private CA's or a proxy's fails with 20 too, not only one sent
    # without its intermediate.
    return (
        "expected for DSM's own certificate, signed by a CA the NAS makes for itself (a "
        "certificate from any CA this machine doesn't trust, such as a private CA or a proxy's, "
        "fails this way too, as does one the NAS sends without its CA's intermediate)"
    )


_EXPIRED = 10
# Hostname mismatch (62) and IP address mismatch (64).
_WRONG_NAME = frozenset({62, 64})
# Codes about who signed it (no trusted issuer found, a signature that doesn't verify,
# self-signed): only these get the hint about the CA file and DSM's intermediate. A hint,
# never a verdict: see _ca_file_advice.
_SIGNER_CODES = frozenset({2, 7, 18, 19, 20, 21})
# A certificate in the chain that isn't allowed to sign: path length exceeded (25), an
# invalid CA certificate (79, which OpenSSL 3 also gives for a CA without CA:TRUE).
_PATH_TOO_LONG = 25
_NOT_A_SIGNER = frozenset({_PATH_TOO_LONG, 79})


def untrusted_signer(failure: ssl.SSLCertVerificationError) -> bool:
    """Whether something other than the NAS may have answered, as far as this config can
    tell: a pinned certificate changed, or the CA file's CAs didn't verify the certificate
    (for any reason: its verify code can't tell an attacker from a misconfiguration). Only
    the user can say whether that's expected."""
    return isinstance(failure, CertificateChanged | NotSignedByCaFile)


def failure_advice(
    host: str | None,
    failure: ssl.SSLCertVerificationError,
    *,
    port: int | None = None,
    presented: str | None = None,
    in_check: bool = False,
    trusted_elsewhere: bool = False,
) -> str:
    """What a certificate failure means and what to do, one paragraph (check, setup, serve).
    ``trusted_elsewhere``: under a CA file, the CAs httpx trusts verify the certificate for
    this host (``check`` reads it).
    ``host`` is None where the caller doesn't know it (an error after connecting);
    ``presented`` is the fingerprint of the certificate that failed, when the caller read it
    (``check`` and ``setup -c`` do); ``in_check`` is True in ``check`` itself, which then
    doesn't send the user to ``check`` for it.

    Worded by OpenSSL's verify code: only one DSM's own certificate gives is called DSM's own.
    """
    nas = f"The NAS at {host}" if host else "The NAS"
    command = nas_fingerprint_command(port)
    if isinstance(failure, CertificateChanged):
        return (
            f"{nas} presented a different certificate from the one this config "
            f"trusts (connection.tls_fingerprint): {failure}. DSM replaces its own certificate "
            "every year, about two weeks before it expires, and installing a certificate in "
            "DSM changes it too. If you expect that, compare the new fingerprint with the "
            f"NAS's own, over SSH (`{command}`), and if they match put it in "
            "connection.tls_fingerprint, then restart your MCP client. If you don't expect it, "
            "something may be pretending to be the NAS: don't."
        )
    code = failure.verify_code
    if presented is not None:
        pin = (
            f"its SHA-256 fingerprint is {shown(presented)}: compare it with the NAS's own, "
            f"over SSH (`{command}`), and if they match set connection.tls_fingerprint to it "
            "(in place of any connection.tls_ca_file)"
        )
    elif in_check:
        pin = (
            f"read its fingerprint on the NAS, over SSH (`{command}`), and put it in "
            "connection.tls_fingerprint (in place of any connection.tls_ca_file)"
        )
    else:
        pin = (
            f"{CHECK_COMMAND} shows its fingerprint, to compare with the NAS's own and put in "
            "connection.tls_fingerprint (in place of any connection.tls_ca_file)"
        )
    failed = f"TLS certificate verification failed{f' for {host}' if host else ''}: {failure}."
    if isinstance(failure, NotSignedByCaFile):
        advice = _ca_file_advice(
            code,
            presented=presented,
            in_check=in_check,
            command=command,
            trusted_elsewhere=trusted_elsewhere,
        )
        return f"{failed} {advice}"
    if code in _DSM_OWN:
        return (
            # The CA file's conditions (the user's own CA, never DSM's; a host name the
            # certificate holds) are in docs/https.md, not here (pre-QA r1 to r3 on #895).
            f"{failed} That's {dsm_own_note(code)}: to trust it, {pin}. Or install a "
            f"trusted certificate in DSM; for one from your own CA, see {_HTTPS_DOC} for "
            "connection.tls_ca_file."
        )
    if code in _WRONG_NAME:
        cause = (
            "The certificate doesn't name the host this config connects to: set "
            "connection.host to a name or address it holds"
        )
    elif code == _EXPIRED:
        cause = f"The certificate has expired: renew it in {_DSM_CERTIFICATES}"
    elif code in _NOT_A_SIGNER:
        cause = (
            "A certificate in its chain isn't allowed to sign certificates (a CA certificate "
            "without CA:TRUE, or a chain longer than a CA allows): reissue it with the CA, "
            f"and install it in {_DSM_CERTIFICATES}"
        )
    else:
        cause = (
            f"Check the certificate in {_DSM_CERTIFICATES}, or set "
            "connection.tls_ca_file to the CA that signed it"
        )
    return f"{failed} {cause}. To trust exactly this certificate instead, {pin}."


_DSM_CERTIFICATES = "DSM (Control Panel > Security > Certificate)"
_HTTPS_DOC = "https://github.com/cmeans/mcp-synology/blob/main/docs/https.md#the-certificate"


def _ca_file_advice(
    code: int | None,
    *,
    presented: str | None,
    in_check: bool,
    command: str,
    trusted_elsewhere: bool = False,
) -> str:
    """A certificate the CAs in tls_ca_file refused. The warning and the way to tell whether
    it's the NAS's come first; its verify code then only suggests the likely cause if it is:
    never whether it is: an attacker without the CA's key can make OpenSSL stop at whichever
    check it likes first (a name, a purpose, Python 3.13+'s strict checks), and a NAS that
    doesn't send its intermediate gives the same 20 as a stranger's certificate. Pre-QA r8
    to r12 on #887."""
    warning = (
        "The CAs in connection.tls_ca_file, which this config verifies against, refused it, "
        "and something may be pretending to be the NAS: change nothing until you know it's "
        "the NAS's."
    )
    if presented is not None:
        tell = (
            f"Its SHA-256 fingerprint is {shown(presented)}: compare it with the NAS's own, "
            f"over SSH (`{command}`). If they match, it's the NAS's, and setting "
            "connection.tls_fingerprint to it (in place of connection.tls_ca_file) trusts "
            "exactly it."
        )
        if trusted_elsewhere:
            tell += (
                " The CAs httpx trusts verify it for this host, so removing "
                "connection.tls_ca_file would work too."
            )
    elif in_check:
        tell = (
            f"The NAS's own fingerprint, read over SSH (`{command}`) and set as "
            "connection.tls_fingerprint (in place of connection.tls_ca_file), trusts only the "
            "NAS's certificate."
        )
    else:
        tell = (
            f"{CHECK_COMMAND} shows its fingerprint, to compare with the NAS's own, over SSH "
            f"(`{command}`), and put in connection.tls_fingerprint (in place of "
            "connection.tls_ca_file)."
        )
    if code in _WRONG_NAME:
        hint = (
            "it doesn't name the host this config connects to: set connection.host to a name "
            "or address it holds"
        )
    elif code == _EXPIRED:
        hint = (
            "a certificate in its chain has expired, or this machine's clock is ahead: check "
            "the clock first, then the dates of the NAS's certificate, an intermediate it "
            "sends and the CA in connection.tls_ca_file. Renew the one that expired with your "
            f"CA and install it in {_DSM_CERTIFICATES}, or replace the CA file"
        )
    elif code == _PATH_TOO_LONG:
        hint = (
            "a CA in its chain allows fewer CAs below it than the chain has: put the "
            "intermediate that issued the NAS's certificate in connection.tls_ca_file, or "
            "reissue the CA without that limit"
        )
    elif code in _NOT_A_SIGNER:
        hint = (
            "a certificate in its chain isn't a CA but signed one: reissue the NAS's "
            f"certificate from a real CA and install it in {_DSM_CERTIFICATES}, or, if it's "
            "the CA in connection.tls_ca_file, make a new CA with CA:TRUE"
        )
    elif code in _SIGNER_CODES:
        # Self-signed, another CA's, a chain DSM sends without its intermediate, or a
        # replaced certificate: nothing in the code tells these apart.
        hint = (
            f"check the certificate in {_DSM_CERTIFICATES} and the CA in "
            "connection.tls_ca_file: the file may not hold the CA that signed it, DSM may "
            "not send the intermediate CA that did (import the certificate with it), or the "
            "certificate was replaced"
        )
    else:  # Not yet valid, its purpose, Python 3.13+'s strict checks, …
        hint = (
            f"check the certificate in {_DSM_CERTIFICATES} and the CA in "
            'connection.tls_ca_file for the reason given after "certificate verify '
            "failed:\" (for a certificate not yet valid, also this machine's clock and that "
            "of whatever issued it)"
        )
    # The one fix that works for any of them, DSM's own certificate (which names only
    # `synology`) included (pre-QA r12 and r13 on #887).
    return (
        f"{warning} {tell} If it is the NAS's certificate, {hint}; or trust it by its "
        "fingerprint, which works whatever signed it and whatever names it holds."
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
    # OpenSSL's verify code when it failed on who signed it, as DSM's own certificate does.
    dsm_own: int | None = None


class _Presented(ssl.SSLError):
    """Raised right after a handshake that passed its context's checks, carrying the
    certificate's fingerprint, so a probe sends nothing past the handshake."""

    def __init__(self, fingerprint: str) -> None:
        super().__init__(fingerprint)
        self.fingerprint = fingerprint

    def __str__(self) -> str:
        return "certificate read"


def _reading(context: ssl.SSLContext) -> ssl.SSLContext:
    """``context``, made to stop every connection right after its handshake (and its own
    checks), with the certificate's fingerprint in a ``_Presented``."""

    def stop(der: bytes | None) -> None:
        raise _Presented(fingerprint_of(der or b""))

    class ReadingObject(ssl.SSLObject):
        def do_handshake(self) -> None:
            super().do_handshake()
            stop(self.getpeercert(binary_form=True))

    class ReadingSocket(ssl.SSLSocket):
        def do_handshake(self, block: bool = False) -> None:
            super().do_handshake(block)
            stop(self.getpeercert(binary_form=True))

    context.sslobject_class = ReadingObject
    context.sslsocket_class = ReadingSocket
    return context


def probe_certificate(host: str, port: int, timeout: float) -> Probe:
    """Read the NAS's certificate as the client would get it, for ``setup`` and ``check``.

    Through httpx itself, so the same proxy (``HTTPS_PROXY``), name lookup, host encoding
    and trusted CAs (certifi's, or ``SSL_CERT_FILE``) as the real connection: first
    verified; when that fails on the certificate, again without the host-name check, to
    tell a certificate a trusted CA signed for another name from one no CA signed; then,
    if needed, unverified, to read the certificate that failed. Each connection stops right
    after the TLS handshake: no request is sent. Raises ``OSError`` when no TLS connection
    could be made.
    """
    url = f"https://{host}:{port}/"

    def read(context: ssl.SSLContext) -> str:
        try:
            with httpx.Client(verify=_reading(context), timeout=timeout) as client:
                client.get(url)
        except httpx.TransportError as e:
            if isinstance(got := _in_chain(e, _Presented), _Presented):
                return got.fingerprint
            if (failure := _in_chain(e, ssl.SSLCertVerificationError)) is not None:
                raise failure from None
            raise OSError(f"{type(e).__name__}: {e}" if str(e) else type(e).__name__) from e
        raise OSError("the NAS answered before the handshake ended")  # pragma: no cover

    try:
        return Probe(True, read(httpx.create_ssl_context()))
    except ssl.SSLCertVerificationError as e:
        reason = e.verify_message or e.reason or str(e)
        dsm_own = e.verify_code if e.verify_code in _DSM_OWN else None
    chain_only = httpx.create_ssl_context()
    chain_only.check_hostname = False
    try:
        return Probe(False, read(chain_only), reason, other_name=True)
    except ssl.SSLCertVerificationError:
        pass
    unverified = httpx.create_ssl_context(verify=False)
    return Probe(False, read(unverified), reason, dsm_own=dsm_own)
