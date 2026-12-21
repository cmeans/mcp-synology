"""Which certificate a connection to the NAS trusts (#577): `core/tls.py`.

Against a real local HTTPS server with a certificate no CA here signed, as DSM's own is: the
fingerprint pin, the CA file, setup's probe, and what check and serve say when the pinned
certificate changes.
"""

from __future__ import annotations

import datetime
import http.server
import os
import socket
import ssl
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import httpx
import pytest
from click.testing import CliRunner

from mcp_synology.cli import check, main
from mcp_synology.cli.setup import certificate
from mcp_synology.cli.setup.interactive import _points_at
from mcp_synology.core import tls
from mcp_synology.core.client import DsmClient
from mcp_synology.core.config.models import AppConfig

# Taken before tests/conftest.py replaces them for every test (no network in unit tests).
_SETUP_PROBE = certificate._probe_certificate
_CHECK_PROBE = check._presented_certificate

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@dataclass(frozen=True)
class Nas:
    """A local HTTPS server: its port, certificate (PEM file), fingerprint and CA file."""

    port: int
    cert_file: Path
    fingerprint: str


def _make_cert(
    folder: Path, name: str, *, ip: bool, issuer: str | None = None
) -> tuple[Path, Path, bytes]:
    pytest.importorskip("cryptography")
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]) if issuer else subject
        )
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    )
    if ip:  # so a CA file of this certificate verifies 127.0.0.1, host name included
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
    cert = builder.sign(key, hashes.SHA256())
    cert_file, key_file = folder / f"{name}.pem", folder / f"{name}.key"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_file, key_file, cert.public_bytes(serialization.Encoding.DER)


def _make_chain(folder: Path) -> tuple[Path, Path, Path, Path]:
    """A root CA, an intermediate it signed and a leaf for 127.0.0.1 the intermediate
    signed: root, intermediate, leaf and the leaf's key, as PEM files."""
    pytest.importorskip("cryptography")
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.datetime.now(datetime.UTC)
    made: dict[str, tuple[x509.Certificate, ec.EllipticCurvePrivateKey]] = {}

    def issue(name: str, signer: str | None, *, ca: bool, path_length: int | None) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        issuer_cert, issuer_key = made[signer] if signer else (None, key)
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer_cert.subject if issuer_cert else subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=path_length), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()),
                critical=False,
            )
        )
        if ca:
            builder = builder.add_extension(
                x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                critical=True,
            )
        else:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False,
            )
        made[name] = (builder.sign(issuer_key, hashes.SHA256()), key)

    issue("root", None, ca=True, path_length=1)
    issue("intermediate", "root", ca=True, path_length=0)
    issue("leaf", "intermediate", ca=False, path_length=None)
    paths = []
    for name in ("root", "intermediate", "leaf"):
        path = folder / f"{name}.pem"
        path.write_bytes(made[name][0].public_bytes(serialization.Encoding.PEM))
        paths.append(path)
    key_file = folder / "leaf.key"
    key_file.write_bytes(
        made["leaf"][1].private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return paths[0], paths[1], paths[2], key_file


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b'{"success": true, "data": {}}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


class _Server6(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _serve(
    tmp_path: Path, name: str, *, ip: bool, ipv6: bool = False, issuer: str | None = None
) -> Iterator[Nas]:
    cert_file, key_file, der = _make_cert(tmp_path, name, ip=ip, issuer=issuer)
    server = (
        _Server6(("::1", 0), _Handler)
        if ipv6
        else http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_file, key_file)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Nas(server.server_address[1], cert_file, tls.fingerprint_of(der))
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def nas(tmp_path: Path) -> Iterator[Nas]:
    """Naming only `synology`, as DSM's own does; self-signed, where DSM's own is signed by a CA
    the NAS doesn't send (#895): both fail who-signed-it, and the pin skips that check."""
    yield from _serve(tmp_path, "synology", ip=False)


@pytest.fixture
def nas_for_ip(tmp_path: Path) -> Iterator[Nas]:
    """A certificate naming 127.0.0.1, its own CA: what a private CA's would verify."""
    yield from _serve(tmp_path, "own-ca", ip=True)


async def _get(nas: Nas, **settings: Any) -> int:
    async with DsmClient(f"https://127.0.0.1:{nas.port}", **settings) as client:
        assert client._http is not None
        response = await client._http.get(f"https://127.0.0.1:{nas.port}/webapi/query.cgi")
        return response.status_code


@pytest.fixture
def nas6(tmp_path: Path) -> Iterator[Nas]:
    """DSM's kind, on ::1 (skipped where IPv6 loopback isn't available)."""
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
    except OSError:
        pytest.skip("no IPv6 loopback")
    yield from _serve(tmp_path, "synology", ip=False, ipv6=True)


def _verify_error(code: int, message: str) -> ssl.SSLCertVerificationError:
    failure = ssl.SSLCertVerificationError(1, message)
    failure.verify_code = code
    failure.verify_message = message
    return failure


class TestFingerprints:
    def test_forms_it_takes(self) -> None:
        plain = "ab" * 32
        assert tls.normalized(":".join(["AB"] * 32)) == plain
        assert tls.normalized(" ".join(["ab"] * 32)) == plain
        assert tls.fingerprint_problem(plain) is None
        assert tls.shown(plain) == ":".join(["AB"] * 32)

    @pytest.mark.parametrize(
        "line",
        [
            "sha256 Fingerprint=" + ":".join(["AB"] * 32),  # OpenSSL 3
            "SHA256 Fingerprint=" + ":".join(["AB"] * 32),  # OpenSSL 1.1
        ],
    )
    def test_openssls_own_line(self, line: str) -> None:
        """What the NAS-side command prints, pasted as it is."""
        assert tls.fingerprint_problem(line) is None
        assert tls.normalized(line) == "ab" * 32

    @pytest.mark.parametrize("value", ["", "ab" * 31, "ab" * 33, "zz" * 32, "sha256:" + "ab" * 32])
    def test_what_isnt_one(self, value: str) -> None:
        problem = tls.fingerprint_problem(value)
        assert problem is not None
        assert value not in problem or not value


class TestPinnedConnections:
    async def test_the_pinned_certificate_connects(self, nas: Nas) -> None:
        assert await _get(nas, tls_fingerprint=nas.fingerprint) == 200

    async def test_another_certificate_is_refused_before_anything_is_sent(self, nas: Nas) -> None:
        other = "cd" * 32
        with pytest.raises(httpx.ConnectError) as raised:
            await _get(nas, tls_fingerprint=other)
        failure = tls.tls_failure(raised.value)
        assert isinstance(failure, tls.CertificateChanged)
        assert failure.expected == other
        assert failure.presented == nas.fingerprint
        # Not SSLError's tuple repr: every message quotes it.
        assert str(failure) == (
            f"the certificate's SHA-256 is {tls.shown(nas.fingerprint)}, "
            f"not the trusted {tls.shown(other)}"
        )
        assert failure.strerror == str(failure)  # anyio reads strerror

    async def test_a_relogin_waiter_gets_the_same_advice(self, nas: Nas) -> None:
        """A failed login is kept for the calls waiting on it as a detached copy (#461):
        the certificate failure stays its cause, so they're told the same."""
        from mcp_synology.core.errors import detached_copy

        with pytest.raises(httpx.ConnectError) as raised:
            await _get(nas, tls_fingerprint="cd" * 32)
        copy = detached_copy(raised.value)
        assert copy is not None
        assert copy.__traceback__ is None
        failure = tls.tls_failure(copy)
        assert isinstance(failure, tls.CertificateChanged)
        assert failure.presented == nas.fingerprint
        assert failure.__traceback__ is None
        assert failure.strerror == str(failure)  # kept by the copy too, as the original has it

    async def test_without_a_pin_the_self_signed_certificate_fails(self, nas: Nas) -> None:
        with pytest.raises(httpx.ConnectError) as raised:
            await _get(nas)
        failure = tls.tls_failure(raised.value)
        assert failure is not None
        assert not isinstance(failure, tls.CertificateChanged)

    async def test_a_ca_file_verifies_what_it_signed(self, nas_for_ip: Nas) -> None:
        assert await _get(nas_for_ip, tls_ca_file=str(nas_for_ip.cert_file)) == 200

    async def test_a_ca_file_under_home(
        self, nas_for_ip: Nas, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The config keeps `~` (README's own example): the client expands it."""
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "my-ca.pem").write_bytes(nas_for_ip.cert_file.read_bytes())
        assert await _get(nas_for_ip, tls_ca_file="~/my-ca.pem") == 200

    async def test_a_ca_file_trusts_only_its_own_cas(
        self, nas_for_ip: Nas, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A certificate the default CAs trust (here through SSL_CERT_FILE, which OpenSSL's
        default store reads) is refused when tls_ca_file's CA didn't sign it."""
        monkeypatch.setenv("SSL_CERT_FILE", str(nas_for_ip.cert_file))
        assert await _get(nas_for_ip) == 200  # the default CAs trust it
        (tmp_path / "other").mkdir()
        other, _, _ = _make_cert(tmp_path / "other", "other-ca", ip=True)
        with pytest.raises(httpx.ConnectError) as raised:
            await _get(nas_for_ip, tls_ca_file=str(other))
        assert isinstance(tls.tls_failure(raised.value), tls.NotSignedByCaFile)

    def test_a_ca_file_refusal_on_a_plain_socket(self, nas_for_ip: Nas, tmp_path: Path) -> None:
        (tmp_path / "other").mkdir()
        other, _, _ = _make_cert(tmp_path / "other", "other-ca", ip=True)
        context = tls.ssl_context(verify_ssl=True, ca_file=str(other))
        assert isinstance(context, ssl.SSLContext)
        with (
            socket.create_connection(("127.0.0.1", nas_for_ip.port), timeout=5) as raw,
            pytest.raises(tls.NotSignedByCaFile) as raised,
        ):
            context.wrap_socket(raw, server_hostname="127.0.0.1")
        assert raised.value.verify_code in (18, 19)
        assert raised.value.verify_message
        assert raised.value.strerror == str(raised.value)  # anyio reads it
        assert isinstance(raised.value.__cause__, ssl.SSLCertVerificationError)
        assert not isinstance(raised.value.__cause__, tls.NotSignedByCaFile)

    @pytest.mark.parametrize("in_file", ["root", "intermediate"])
    async def test_a_ca_file_with_an_intermediate_ca(self, tmp_path: Path, in_file: str) -> None:
        """A private CA's issuing intermediate in the file verifies on every Python, not
        only on 3.13+, where VERIFY_X509_PARTIAL_CHAIN is the default (pre-QA r9 on #887).
        The NAS sends its leaf and the intermediate, as a CA's bundle is installed."""
        root, intermediate, leaf, key = _make_chain(tmp_path)
        chain = tmp_path / "chain.pem"
        chain.write_bytes(leaf.read_bytes() + intermediate.read_bytes())
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(chain, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            nas = Nas(server.server_address[1], leaf, "")
            ca = root if in_file == "root" else intermediate
            assert await _get(nas, tls_ca_file=str(ca)) == 200
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    async def test_a_ca_file_still_checks_the_host_name(self, nas: Nas) -> None:
        """DSM's own certificate names only `synology`: its CA can't verify an address."""
        with pytest.raises(httpx.ConnectError) as raised:
            await _get(nas, tls_ca_file=str(nas.cert_file))
        failure = tls.tls_failure(raised.value)
        assert isinstance(failure, tls.NotSignedByCaFile)
        # Its CA did sign it: an IP address mismatch (64). Still a warning: a code can't
        # tell that from an attacker's certificate.
        assert failure.verify_code == 64
        assert tls.untrusted_signer(failure)
        advice = tls.failure_advice("127.0.0.1", failure)
        assert "it doesn't name the host this config connects to" in advice
        assert "something may be pretending to be the NAS" in advice


class TestProbe:
    def test_a_self_signed_certificate(self, nas: Nas) -> None:
        probe = tls.probe_certificate("127.0.0.1", nas.port, timeout=5)
        assert probe == tls.Probe(False, nas.fingerprint, probe.reason, dsm_own=18)
        assert probe.reason

    def test_a_certificate_this_machine_trusts(
        self, nas_for_ip: Nas, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # OpenSSL's default trust store, which create_default_context loads, read from here.
        monkeypatch.setenv("SSL_CERT_FILE", str(nas_for_ip.cert_file))
        probe = tls.probe_certificate("127.0.0.1", nas_for_ip.port, timeout=5)
        assert probe == tls.Probe(True, nas_for_ip.fingerprint)

    def test_trusted_but_for_another_name(
        self, nas_for_ip: Nas, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A CA-signed certificate reached by a name it doesn't hold: the name is wrong."""
        monkeypatch.setenv("SSL_CERT_FILE", str(nas_for_ip.cert_file))
        probe = tls.probe_certificate("localhost", nas_for_ip.port, timeout=5)
        assert not probe.verified
        assert probe.other_name
        assert probe.fingerprint == nas_for_ip.fingerprint

    def test_a_bracketed_ipv6_address(self, nas6: Nas) -> None:
        probe = tls.probe_certificate("[::1]", nas6.port, timeout=5)
        assert probe.fingerprint == nas6.fingerprint

    def test_an_unknown_ca_is_worded_as_dsms_own(self, tmp_path: Path) -> None:
        """Signed by a CA nobody trusts, which the server doesn't send, as DSM's own certificate
        is (#895): code 20, worded as DSM's own, with the intermediate caveat."""
        served = _serve(tmp_path, "nas", ip=False, issuer="Some Private CA")
        nas = next(served)
        try:
            probe = tls.probe_certificate("127.0.0.1", nas.port, timeout=5)
        finally:
            served.close()
        assert not probe.verified
        assert probe.dsm_own == 20
        assert not probe.other_name
        assert probe.fingerprint == nas.fingerprint

    def test_inside_a_certificate_failure_being_handled(self, nas: Nas) -> None:
        """check probes while the real connection's failure is handled: a probe that can't
        connect is a connection error, not that outer certificate failure (round 3)."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        attempts: list[object] = []
        real = httpx.Client

        def counting(*args: Any, **kwargs: Any) -> httpx.Client:
            attempts.append(kwargs.get("verify"))
            return real(*args, **kwargs)

        try:
            with httpx.Client(verify=True) as client:
                client.get(f"https://127.0.0.1:{nas.port}/")
        except httpx.ConnectError:
            with (
                patch("mcp_synology.core.tls.httpx.Client", side_effect=counting),
                pytest.raises(OSError) as raised,
            ):
                tls.probe_certificate("127.0.0.1", closed, timeout=5)
        assert not isinstance(raised.value, ssl.SSLCertVerificationError)
        assert len(attempts) == 1

    def test_through_the_proxy_httpx_uses(self, nas: Nas, monkeypatch: pytest.MonkeyPatch) -> None:
        """The probe goes where the client goes: through HTTPS_PROXY, not around it, so it
        can't show a certificate the client never gets."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{closed}")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        with pytest.raises(OSError):
            tls.probe_certificate("127.0.0.1", nas.port, timeout=5)

    def test_trusts_what_httpx_trusts(self, nas: Nas) -> None:
        """certifi's CAs (or SSL_CERT_FILE), as the client's verify=True, not the system's."""
        with patch(
            "mcp_synology.core.tls.httpx.create_ssl_context", wraps=httpx.create_ssl_context
        ) as made:
            tls.probe_certificate("127.0.0.1", nas.port, timeout=5)
        assert made.call_args_list[0].args == ()
        assert made.call_args_list[0].kwargs == {}

    def test_nothing_is_sent_past_the_handshake(self, tmp_path: Path) -> None:
        """Each connection stops right after the handshake: the server sees no request."""
        cert_file, key_file, _ = _make_cert(tmp_path, "synology", ip=False)
        seen: list[bytes] = []
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert_file, key_file)

        def serve() -> None:
            for _ in range(3):  # verified, then chain only, then unverified
                conn, _addr = listener.accept()
                try:
                    with context.wrap_socket(conn, server_side=True) as tls_conn:
                        tls_conn.settimeout(2)
                        seen.append(tls_conn.recv(1024))
                except (OSError, ssl.SSLError):
                    pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            probe = tls.probe_certificate("127.0.0.1", listener.getsockname()[1], timeout=5)
        finally:
            thread.join(10)
            listener.close()
        assert probe.dsm_own == 18
        assert all(not data for data in seen), seen

    def test_setup_probes_with_a_timeout(self) -> None:
        with patch("mcp_synology.core.tls.probe_certificate") as probe:
            _SETUP_PROBE("nas.local", 5001)
        probe.assert_called_once_with("nas.local", 5001, timeout=10)

    def test_the_pin_on_a_plain_socket(self, nas: Nas) -> None:
        """setup and the sync side of httpx use SSLSocket, not SSLObject."""
        import socket

        good = tls.ssl_context(verify_ssl=True, fingerprint=nas.fingerprint)
        bad = tls.ssl_context(verify_ssl=True, fingerprint="cd" * 32)
        assert isinstance(good, ssl.SSLContext)
        assert isinstance(bad, ssl.SSLContext)
        with (
            socket.create_connection(("127.0.0.1", nas.port), timeout=5) as raw,
            good.wrap_socket(raw, server_hostname="127.0.0.1") as wrapped,
        ):
            assert wrapped.version()
        with (
            socket.create_connection(("127.0.0.1", nas.port), timeout=5) as raw,
            pytest.raises(tls.CertificateChanged),
        ):
            bad.wrap_socket(raw, server_hostname="127.0.0.1")

    def test_tls_1_2_at_least(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Both contexts the server builds refuse TLS 1.0 and 1.1 themselves, whatever
        Python's default (CodeQL on #887). Every DSM 7 TLS/SSL profile offers TLS 1.2 or 1.3
        (Modern: 1.3 only)."""
        made = ssl.create_default_context

        def lax(*args: Any, **kwargs: Any) -> ssl.SSLContext:
            context = made(*args, **kwargs)
            context.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
            return context

        monkeypatch.setattr("mcp_synology.core.tls.ssl.create_default_context", lax)
        ca = tmp_path / "ca.pem"
        cert_file, _, _ = _make_cert(tmp_path, "nas.local", ip=False)
        ca.write_bytes(cert_file.read_bytes())
        for context in (
            tls.ssl_context(verify_ssl=True, fingerprint="ab" * 32),
            tls.ssl_context(verify_ssl=True, ca_file=str(ca)),
        ):
            assert isinstance(context, ssl.SSLContext)
            assert context.minimum_version == ssl.TLSVersion.TLSv1_2

    def test_nothing_listening(self) -> None:
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with pytest.raises(OSError):
            tls.probe_certificate("127.0.0.1", port, timeout=5)


def _config(tmp_path: Path, port: int, extra: str) -> Path:
    path = tmp_path / "c.yaml"
    path.write_text(
        "schema_version: 1\n"
        f"connection: {{host: 127.0.0.1, port: {port}, https: true, timeout: 5{extra}}}\n"
        "auth: {username: x, password: y}\nmodules: {filestation: }\n"
    )
    return path


class TestCheck:
    def test_a_changed_certificate_names_both_fingerprints(self, tmp_path: Path, nas: Nas) -> None:
        trusted = "cd" * 32
        config = _config(tmp_path, nas.port, f", tls_fingerprint: '{trusted}'")
        result = CliRunner().invoke(main, ["check", "-c", str(config)])
        assert result.exit_code == 1, result.output
        out = " ".join(result.output.split())
        assert "presented a different certificate from the one this config trusts" in out
        assert tls.shown(nas.fingerprint) in out
        assert tls.shown(trusted) in out
        assert "DSM replaces its own certificate every year" in out
        assert tls.nas_fingerprint_command(nas.port) in out
        assert "Traceback" not in result.output
        assert "('" not in out  # not SSLError's tuple repr

    def test_an_unpinned_certificate_shows_its_fingerprint(
        self, tmp_path: Path, nas: Nas, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What `verify_ssl: false`'s warning sends the user to: check shows what to pin."""
        monkeypatch.setattr(check, "_presented_certificate", _CHECK_PROBE)
        config = _config(tmp_path, nas.port, "")
        result = CliRunner().invoke(main, ["check", "-c", str(config)])
        assert result.exit_code == 1, result.output
        out = " ".join(result.output.split())
        assert f"its SHA-256 fingerprint is {tls.shown(nas.fingerprint)}" in out
        assert tls.nas_fingerprint_command(nas.port) in out
        assert "set connection.tls_fingerprint to it" in out

    def test_a_probe_that_fails_shows_no_fingerprint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import signal

        handlers: list[object] = []

        def refused(*_: Any, **__: Any) -> tls.Probe:
            handlers.append(signal.getsignal(signal.SIGINT))
            raise ConnectionRefusedError(111, "refused")

        before = signal.getsignal(signal.SIGINT)
        monkeypatch.setattr("mcp_synology.core.tls.probe_certificate", refused)
        assert _CHECK_PROBE("nas", 5001) is None
        # Ctrl-C reaches a blocking probe inside asyncio.run, then the handler goes back.
        assert handlers == [signal.default_int_handler]
        assert signal.getsignal(signal.SIGINT) is before

    def test_a_certificate_that_verifies_shows_no_fingerprint(
        self, nas_for_ip: Nas, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(nas_for_ip.cert_file))
        probe = _CHECK_PROBE("127.0.0.1", nas_for_ip.port)
        assert probe is not None
        assert probe.verified
        # Not shown to a default-CA user (it failed with those CAs a moment ago) …
        from mcp_synology.cli.check import connection_failure_message

        monkeypatch.setattr(check, "_presented_certificate", _CHECK_PROBE)
        exc = httpx.ConnectError("x")
        exc.__cause__ = _verify_error(20, "unable to get local issuer certificate")
        message = connection_failure_message(
            f"https://127.0.0.1:{nas_for_ip.port}", "127.0.0.1", exc
        )
        assert tls.shown(nas_for_ip.fingerprint) not in message
        # … but to a CA-file user, with the note that httpx's CAs would do (pre-QA r12).
        exc.__cause__ = tls.NotSignedByCaFile(exc.__cause__)
        message = connection_failure_message(
            f"https://127.0.0.1:{nas_for_ip.port}", "127.0.0.1", exc
        )
        assert tls.shown(nas_for_ip.fingerprint) in message
        assert "removing connection.tls_ca_file would work too" in message
        # Not said when httpx's CAs don't verify it either.
        monkeypatch.setattr(
            check,
            "_presented_certificate",
            lambda *_: tls.Probe(False, nas_for_ip.fingerprint),
        )
        message = connection_failure_message(
            f"https://127.0.0.1:{nas_for_ip.port}", "127.0.0.1", exc
        )
        assert tls.shown(nas_for_ip.fingerprint) in message
        assert "would work too" not in message

    def test_check_doesnt_send_the_user_to_check(self) -> None:
        from mcp_synology.cli.check import connection_failure_message

        failure = _verify_error(18, "self-signed certificate")
        exc = httpx.ConnectError("x")
        exc.__cause__ = failure
        message = connection_failure_message("https://nas:5001", "nas", exc)
        assert "check --config" not in message
        assert "localhost:5001" in message

    def test_the_https_default_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """httpx gives no port for https's own 443: the probe and the command still use it."""
        from mcp_synology.cli.check import connection_failure_message

        asked: list[int] = []
        monkeypatch.setattr(
            check,
            "_presented_certificate",
            lambda _h, port: asked.append(port) or tls.Probe(False, "ab" * 32),
        )
        exc = httpx.ConnectError("x")
        exc.__cause__ = _verify_error(18, "self-signed certificate")
        message = connection_failure_message("https://nas:443", "nas", exc)
        assert asked == [443]
        assert "localhost:443" in message
        assert tls.shown("ab" * 32) in message

    def test_a_fingerprint_it_cant_read(self) -> None:
        failure = _verify_error(18, "self-signed certificate")
        assert "check --config <your config file>' shows its fingerprint" in (
            tls.failure_advice("nas", failure)
        )
        # check itself doesn't send the user to check.
        in_check = tls.failure_advice("nas", failure, in_check=True)
        assert "check --config" not in in_check
        assert "read its fingerprint on the NAS, over SSH" in in_check

    @pytest.mark.parametrize(
        ("code", "said", "not_said"),
        [
            # A self-signed certificate has no CA to name (pre-QA r1 on #895).
            (18, "expected for DSM's own certificate, which no machine trusts", "intermediate"),
            (19, "expected for DSM's own certificate, which no machine trusts", "intermediate"),
            # DSM's default certificate, signed by the CA the NAS doesn't send (#895).
            (20, "expected for DSM's own certificate", "has expired"),
            (20, "such as a private CA or a proxy's", "has expired"),
            (20, "sends without its CA's intermediate", "has expired"),
            # Only the user's own CA for the CA file, never DSM's (pre-QA r1 and r2 on #895).
            (18, "for one from your own CA, set connection.tls_ca_file to that CA", "signed it"),
            (19, "for one from your own CA, set connection.tls_ca_file to that CA", "signed it"),
            (20, "for one from your own CA, set connection.tls_ca_file to that CA", "signed it"),
            (20, "not DSM's own, which DSM replaces every year", "won't do"),
            (10, "The certificate has expired", "DSM's own"),
            (62, "doesn't name the host this config connects to", "DSM's own"),
            (21, "set connection.tls_ca_file to the CA that signed it", "DSM's own"),
            (25, "isn't allowed to sign certificates", "DSM's own"),
            (79, "isn't allowed to sign certificates", "DSM's own"),
            (64, "doesn't name the host this config connects to", "DSM's own"),
        ],
    )
    def test_worded_by_what_failed(self, code: int, said: str, not_said: str) -> None:
        advice = tls.failure_advice("nas", _verify_error(code, "x"), presented="ab" * 32)
        assert said in advice
        assert not_said not in advice
        assert tls.shown("ab" * 32) in advice

    def test_a_certificate_the_ca_file_didnt_sign(self, tmp_path: Path, nas: Nas) -> None:
        """Not called DSM's own, no advice to set tls_ca_file (it's set), and the warning a
        changed pin gets (QA r1 on #887)."""
        (tmp_path / "ca").mkdir()
        ca, _, _ = _make_cert(tmp_path / "ca", "my-ca", ip=False)
        config = _config(tmp_path, nas.port, f", tls_ca_file: '{ca}'")
        result = CliRunner().invoke(main, ["check", "-c", str(config)])
        assert result.exit_code == 1, result.output
        out = " ".join(result.output.split())
        assert "The CAs in connection.tls_ca_file, which this config verifies against" in out
        assert "something may be pretending to be the NAS: change nothing" in out
        # The warning and the way to tell come before what to change.
        assert out.index("pretending") < out.index("If it is the NAS's certificate")
        command = tls.nas_fingerprint_command(nas.port)
        assert out.index(command) < out.index("If it is the NAS's certificate")
        # check couldn't read the certificate here (tests reach no network): how to pin.
        assert "trusts only the NAS's certificate" in out
        assert "expected for DSM's own certificate" not in out
        assert "Or set connection.tls_ca_file" not in out
        assert tls.nas_fingerprint_command(nas.port) in out

    @pytest.mark.parametrize(
        ("code", "hint"),
        [
            # Self-signed (DSM's own names only `synology`), another CA's, no intermediate
            # sent, replaced: one hint, true for each.
            *((c, "the file may not hold the CA that signed it") for c in (2, 7, 18, 19, 20, 21)),
            (10, "or this machine's clock is ahead: check the clock first"),
            (10, "Renew the one that expired with your CA"),
            (9, "(for a certificate not yet valid, also this machine's clock and that of"),
            (62, "set connection.host to a name or address it holds"),
            (64, "set connection.host to a name or address it holds"),
            (25, "put the intermediate that issued the NAS's certificate in"),
            (79, "make a new CA with CA:TRUE"),
            *(
                (c, 'for the reason given after "certificate verify failed:"')
                for c in (9, 26, 85, 92)
            ),
        ],
    )
    def test_ca_file_advice_by_code(self, code: int, hint: str) -> None:
        """Every refusal under a CA file warns and sends the user to compare: no verify code
        proves who signed it (an attacker can pick one; pre-QA r10 on #887). The code only
        suggests the cause if it's the NAS's own certificate."""
        failure = tls.NotSignedByCaFile(_verify_error(code, "x"))
        advice = tls.failure_advice("nas", failure, presented="ab" * 32)
        assert "The CAs in connection.tls_ca_file, which this config verifies against, " in advice
        assert "If it is the NAS's certificate, " in advice
        assert hint in advice
        assert "DSM (Control Panel > Security)" not in advice  # its Certificate page
        assert "put the certificate itself" not in advice
        # A hint about the signer only where the code is about the signer (pre-QA r13).
        signer = code in (2, 7, 18, 19, 20, 21)
        assert ("may not hold the CA that signed it" in advice) is signer
        # Every hint ends with the fix that works for any certificate, DSM's own included,
        # in check (fingerprint read or not) and in a tool's reply (pre-QA r14).
        ending = (
            "; or trust it by its fingerprint, which works whatever signed it and whatever "
            "names it holds."
        )
        assert advice.endswith(ending)
        assert tls.failure_advice("nas", failure, port=5001, in_check=True).endswith(ending)
        assert tls.failure_advice("nas", failure, port=5001).endswith(ending)
        # How to tell, with the fingerprint read: compare, then pin.
        assert f"Its SHA-256 fingerprint is {tls.shown('ab' * 32)}" in advice
        assert "If they match, it's the NAS's" in advice
        # serve's variant sends the user to check, with the NAS-side command.
        served = tls.failure_advice("nas", failure, port=5001)
        assert "shows its fingerprint, to compare with the NAS's own" in served
        assert "and put in connection.tls_fingerprint (in place of" in served
        assert tls.nas_fingerprint_command(5001) in served
        assert "something may be pretending to be the NAS: change nothing" in advice
        assert tls.shown("ab" * 32) in advice
        assert "DSM's own certificate" not in advice
        assert "renew it in DSM" not in advice
        assert tls.untrusted_signer(failure)

    def test_an_ip_address_mismatch_is_a_name_mismatch(self) -> None:
        """OpenSSL reports a host given as an address as 64, not 62."""
        advice = tls.failure_advice("10.0.0.5", _verify_error(64, "IP address mismatch"))
        assert "doesn't name the host this config connects to" in advice

    def test_the_pinned_certificate_gets_past_tls(self, tmp_path: Path, nas: Nas) -> None:
        config = _config(tmp_path, nas.port, f", tls_fingerprint: '{tls.shown(nas.fingerprint)}'")
        result = CliRunner().invoke(main, ["check", "-c", str(config)])
        assert "certificate" not in result.output.lower(), result.output


class TestServe:
    def test_a_changed_certificate_is_a_setting_to_fix_not_a_retry(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.server.errors import _unreachable_error

        changed = tls.CertificateChanged("cd" * 32, "ab" * 32)
        exc = httpx.ConnectError(str(changed))
        exc.__cause__ = changed
        with pytest.raises(ToolError) as raised:
            _unreachable_error("https://nas:5001", 30, exc)
        text = str(raised.value)
        assert '"retryable": false' in text
        assert "presented a different certificate" in text
        assert tls.shown("ab" * 32) in text
        assert "Don't retry" in text

    def test_after_connecting_too(self) -> None:
        """A new connection after DSM renewed its certificate (pooled or not)."""
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.server.errors import _transport_error_response

        changed = tls.CertificateChanged("cd" * 32, "ab" * 32)
        exc = httpx.ConnectError(str(changed))
        exc.__cause__ = changed
        exc.request = httpx.Request("GET", "https://nas:5555/webapi/entry.cgi")
        with pytest.raises(ToolError) as raised:
            _transport_error_response(exc)
        text = str(raised.value)
        assert '"retryable": false' in text
        assert "presented a different certificate" in text
        assert "restart your MCP client" in text
        assert "the certificate presented at the NAS's address isn't the one this config" in text
        # The NAS-side command names the port the config uses, read from the request.
        assert "localhost:5555" in text

    def test_the_https_default_port(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.server.errors import _unreachable_error

        changed = tls.CertificateChanged("cd" * 32, "ab" * 32)
        exc = httpx.ConnectError(str(changed))
        exc.__cause__ = changed
        with pytest.raises(ToolError) as raised:
            _unreachable_error("https://nas:443", 30, exc)
        assert "localhost:443" in str(raised.value)

    def test_a_ca_file_refusal_in_a_reply(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.core.errors import detached_copy
        from mcp_synology.server.errors import _transport_error_response

        failure = tls.NotSignedByCaFile(_verify_error(18, "self-signed certificate"))
        exc = httpx.ConnectError(str(failure))
        exc.__cause__ = failure
        # A re-login waiter's copy keeps it too.
        for raised_exc in (exc, detached_copy(exc)):
            assert raised_exc is not None
            with pytest.raises(ToolError) as raised:
                _transport_error_response(raised_exc)
            text = str(raised.value)
            assert "The CAs in connection.tls_ca_file" in text
            assert '"retryable": false' in text
            assert "presented at the NAS's address didn't verify against" in text
            assert "Don't retry" in text

    def test_a_ca_file_name_mismatch_in_a_reply_warns_too(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.server.errors import _transport_error_response

        failure = tls.NotSignedByCaFile(_verify_error(64, "IP address mismatch"))
        exc = httpx.ConnectError(str(failure))
        exc.__cause__ = failure
        with pytest.raises(ToolError) as raised:
            _transport_error_response(exc)
        text = str(raised.value)
        assert "doesn't name the host" in text
        assert "Don't retry" in text

    def test_the_reply_names_the_host_not_the_url(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.server.errors import _unreachable_error

        changed = tls.CertificateChanged("cd" * 32, "ab" * 32)
        exc = httpx.ConnectError(str(changed))
        exc.__cause__ = changed
        with pytest.raises(ToolError) as raised:
            _unreachable_error("https://nas.local:5001", 30, exc)
        text = str(raised.value)
        assert "The NAS at nas.local presented" in text
        assert "https://nas.local" not in text

    def test_the_first_connection_names_the_configs_port(self) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        from mcp_synology.server.errors import _unreachable_error

        changed = tls.CertificateChanged("cd" * 32, "ab" * 32)
        exc = httpx.ConnectError(str(changed))
        exc.__cause__ = changed
        with pytest.raises(ToolError) as raised:
            _unreachable_error("https://nas:5443", 30, exc)
        assert "localhost:5443" in str(raised.value)

    async def test_serve_connects_with_the_pin(self, nas: Nas) -> None:
        """The server's own client takes the config's pin (and its CA file)."""
        from mcp_synology.server.manager import SharedClientManager

        config = AppConfig(
            schema_version=1,
            connection={
                "host": "127.0.0.1",
                "port": nas.port,
                "https": True,
                "tls_fingerprint": "cd" * 32,
            },
            auth={"username": "x", "password": "y"},
            modules={"filestation": {}},
        )
        with patch("mcp_synology.server.manager.DsmClient", wraps=DsmClient) as made:
            manager = SharedClientManager(config)
            with pytest.raises(BaseException):  # noqa: B017, PT011 - any refusal; kwargs below
                await manager.get_client()
            await manager.aclose()
        assert made.call_args.kwargs["tls_fingerprint"] == "cd" * 32
        assert made.call_args.kwargs["tls_ca_file"] is None


class TestConfig:
    def _load(self, connection: dict[str, Any]) -> AppConfig:
        return AppConfig(schema_version=1, connection=connection, modules={"filestation": {}})

    def test_the_fingerprint_is_stored_plain(self) -> None:
        config = self._load({"host": "nas", "https": True, "tls_fingerprint": tls.shown("ab" * 32)})
        assert config.connection is not None
        assert config.connection.tls_fingerprint == "ab" * 32

    @pytest.mark.parametrize(
        ("env", "said"),
        [
            ({"SYNOLOGY_HTTPS": "false"}, "but SYNOLOGY_HTTPS turns https off"),
            ({}, "but https isn't: set https: true"),
        ],
    )
    def test_a_fingerprint_without_https_names_what_turned_it_off(
        self, tmp_path: Path, env: dict[str, str], said: str
    ) -> None:
        from mcp_synology.core.config.loading import load_config

        path = tmp_path / "c.yaml"
        https = "true" if env else "false"
        path.write_text(
            f"schema_version: 1\nconnection: {{host: nas, https: {https}, "
            f"tls_fingerprint: '{'ab' * 32}'}}\nmodules: {{filestation: }}\n"
        )
        clean = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        with patch.dict(os.environ, {**clean, **env}, clear=True), pytest.raises(Exception) as e:
            load_config(path)
        assert said in str(e.value)

    def test_a_relative_ca_file_is_read_from_the_config_folder(self, tmp_path: Path) -> None:
        from mcp_synology.core.config.loading import load_config

        (tmp_path / "ca.pem").write_text("x")
        path = tmp_path / "c.yaml"
        path.write_text(
            "schema_version: 1\nconnection: {host: nas, https: true, tls_ca_file: ca.pem}\n"
            "modules: {filestation: }\n"
        )
        config = load_config(path)
        assert config.connection is not None
        assert config.connection.tls_ca_file == os.path.join(os.path.realpath(tmp_path), "ca.pem")

    @pytest.mark.parametrize(
        ("content", "problem"),
        [("not a certificate\n", "has no CA certificate"), (None, "isn't a file")],
    )
    @pytest.mark.timeout(10)  # a FIFO opened for reading would wait for a writer
    def test_a_ca_file_that_cant_be_used(
        self, tmp_path: Path, content: str | None, problem: str
    ) -> None:
        from mcp_synology.server.validation import _ca_file_problem

        path = tmp_path / "ca.pem"
        if content is None:
            os.mkfifo(path) if hasattr(os, "mkfifo") else path.mkdir()
        else:
            path.write_text(content)
        config = self._load({"host": "nas", "https": True, "tls_ca_file": str(path)})
        found = _ca_file_problem(config)
        assert found is not None
        assert problem in found
        assert "not a certificate" not in found  # the file's text isn't quoted


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any file")
def test_a_ca_file_that_cant_be_read(tmp_path: Path) -> None:
    from mcp_synology.server.validation import _ca_file_problem

    path = tmp_path / "ca.pem"
    path.write_text("x")
    path.chmod(0)
    config = AppConfig(
        schema_version=1,
        connection={"host": "nas", "https": True, "tls_ca_file": str(path)},
        modules={"filestation": {}},
    )
    assert _ca_file_problem(config) == "can't be read (Permission denied)."


class TestPointsAt:
    @pytest.mark.parametrize(
        ("text", "said"),
        [
            ("connection: {host: nas.home, port: 5005}\n", " and points at nas.home:5005"),
            ("connection: {host: nas.home, https: true}\n", " and points at nas.home:5001"),
            ("connection: {host: nas.home}\n", " and points at nas.home:5000"),
            # As the config reads them: a quoted port, https as `on`.
            ("connection: {host: nas.home, port: '5443'}\n", " and points at nas.home:5443"),
            ("connection: {host: nas.home, https: 'on'}\n", " and points at nas.home:5001"),
            ("connection: {host: nas.home, port: 0}\n", " and points at nas.home"),
            ("connection: {port: 5001}\n", " (it names no host)"),
            ("x\n", " (it names no host)"),
            ("connection: {host: [\n", " (it couldn't be read)"),
            # A prompt isn't redacted or escaped: only a valid host is shown.
            ("connection: {host: 'admin:hunter2@nas'}\n", " (it names a host that isn't valid)"),
            ('connection: {host: "nas\\x1b]0;x\\x07"}\n', " (it names a host that isn't valid)"),
        ],
    )
    def test_what_the_overwrite_question_says(self, tmp_path: Path, text: str, said: str) -> None:
        path = tmp_path / "nas.yaml"
        path.write_text(text)
        assert _points_at(path) == said

    @pytest.mark.timeout(10)  # a FIFO opened for reading would wait for a writer
    def test_only_a_regular_file_of_a_sane_size_is_read(self, tmp_path: Path) -> None:
        big = tmp_path / "big.yaml"
        big.write_text("connection: {host: nas}\n" + "#" * (2 * 1024 * 1024))
        assert _points_at(big) == " (it's too big to read)"
        if hasattr(os, "mkfifo"):
            fifo = tmp_path / "fifo.yaml"
            os.mkfifo(fifo)
            # Opening a FIFO for reading waits for a writer: open it non-blocking first.
            fd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
            writer = os.open(fifo, os.O_WRONLY)
            try:
                assert _points_at(fifo) == " (it isn't a regular file)"
            finally:
                os.close(writer)
                os.close(fd)

    def test_the_question_names_it(self, tmp_path: Path) -> None:
        configs = tmp_path / "configs"
        configs.mkdir()
        (configs / "nas.yaml").write_text("connection: {host: 192.168.1.9}\n")
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", configs),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = CliRunner().invoke(main, ["setup"], input="nas.home\nn\n\nread\n\nn\n")
        assert "nas.yaml already exists and points at 192.168.1.9:5000. Overwrite?" in (
            result.output
        )
