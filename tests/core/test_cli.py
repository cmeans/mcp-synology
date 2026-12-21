"""Tests for cli package — CLI subcommands via click CliRunner."""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import os
import socket
import ssl
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx
from click.testing import CliRunner

from mcp_synology import __version__
from mcp_synology.cli import main
from mcp_synology.cli.setup.login import Login, log_in
from mcp_synology.core.client.catalog import ApiCatalog
from mcp_synology.core.tls import Probe

if TYPE_CHECKING:
    from collections.abc import Iterator


class TestCli:
    def test_version(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert __version__ in result.output

    def test_version_short_flag(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["-v"])
        assert result.exit_code == 0
        assert __version__ in result.output

    def test_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0
        assert "mcp-synology" in result.output

    def test_help_short_flag(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["-h"])
        assert result.exit_code == 0
        assert "mcp-synology" in result.output

    def test_serve_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["serve", "--help"])
        assert result.exit_code == 0
        assert "--config" in result.output

    def test_setup_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["setup", "--help"])
        assert result.exit_code == 0
        assert "--config" in result.output
        assert "--list" in result.output

    def test_check_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["check", "--help"])
        assert result.exit_code == 0
        assert "--config" in result.output

    def test_serve_missing_config(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["serve", "--config", "/nonexistent/config.yaml"])
        assert result.exit_code != 0

    def test_serve_missing_config_error_in_red(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["serve", "-c", "/nonexistent/config.yaml"])
        assert result.exit_code != 0
        # Error goes to stderr
        assert "not found" in (result.output + (result.stderr if hasattr(result, "stderr") else ""))

    def test_serve_malformed_yaml_clean_error(self, tmp_path: Path) -> None:
        """serve with a malformed YAML config should exit 1 with a clean Error: line."""
        config_file = tmp_path / "malformed.yaml"
        config_file.write_text("schema_version: 1\nconnection: {host: 1.2.3.4\n")

        runner = CliRunner()
        result = runner.invoke(main, ["serve", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Traceback" not in result.output

    def test_serve_exits_at_once_after_a_signal(self, tmp_path: Path) -> None:
        """After SIGTERM/SIGINT the lifespan has logged out, but the stdio reader thread
        is still blocked on stdin, so serve leaves with os._exit instead of joining it at
        interpreter exit, which hung forever (#402)."""
        config_file = tmp_path / "c.yaml"
        config_file.write_text(
            "schema_version: 1\ninstance_id: t\nconnection: {host: 1.2.3.4}\n"
            "modules: {filestation: {enabled: true}}\n"
        )
        server = MagicMock()
        server.run.side_effect = SystemExit(143)
        with (
            patch("mcp_synology.server.create_server", return_value=server),
            patch("mcp_synology.cli.main.os._exit") as os_exit,
        ):
            CliRunner().invoke(main, ["serve", "-c", str(config_file)])
        server.run.assert_called_once_with(transport="stdio")
        os_exit.assert_called_once_with(143)

    @pytest.mark.parametrize(("code", "exit_code", "printed"), [(None, 0, ""), ("bye", 1, "bye")])
    def test_serve_exit_codes_follow_python(
        self, tmp_path: Path, code: object, exit_code: int, printed: str
    ) -> None:
        config_file = tmp_path / "c.yaml"
        config_file.write_text(
            "schema_version: 1\ninstance_id: t\nconnection: {host: 1.2.3.4}\n"
            "modules: {filestation: {enabled: true}}\n"
        )
        server = MagicMock()
        server.run.side_effect = SystemExit(code)
        with (
            patch("mcp_synology.server.create_server", return_value=server),
            patch("mcp_synology.cli.main.os._exit") as os_exit,
        ):
            result = CliRunner().invoke(main, ["serve", "-c", str(config_file)])
        os_exit.assert_called_once_with(exit_code)
        assert printed in result.output

    def test_serve_returns_normally_on_stdin_eof(self, tmp_path: Path) -> None:
        config_file = tmp_path / "c.yaml"
        config_file.write_text(
            "schema_version: 1\ninstance_id: t\nconnection: {host: 1.2.3.4}\n"
            "modules: {filestation: {enabled: true}}\n"
        )
        server = MagicMock()
        with (
            patch("mcp_synology.server.create_server", return_value=server),
            patch("mcp_synology.cli.main.os._exit") as os_exit,
        ):
            result = CliRunner().invoke(main, ["serve", "-c", str(config_file)])
        assert result.exit_code == 0, result.output
        os_exit.assert_not_called()

    def test_setup_malformed_yaml_clean_error(self, tmp_path: Path) -> None:
        """setup with a malformed YAML config should exit 1 with a clean Error: line."""
        config_file = tmp_path / "malformed.yaml"
        config_file.write_text("schema_version: 1\nconnection: {host: 1.2.3.4\n")

        runner = CliRunner()
        result = runner.invoke(main, ["setup", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Traceback" not in result.output

    def test_setup_discovery_malformed_yaml_clean_error(self, tmp_path: Path) -> None:
        """setup (no -c) with a malformed discovered config should exit cleanly.

        Exercises the discovery path in setup/command.py that uses load_or_exit(None).
        Uses MCP_SYNOLOGY_CONFIG to force discovery to point at the bad file.
        """
        config_file = tmp_path / "discovered.yaml"
        config_file.write_text("schema_version: 1\nconnection: {host: 1.2.3.4\n")

        runner = CliRunner()
        result = runner.invoke(main, ["setup"], env={"MCP_SYNOLOGY_CONFIG": str(config_file)})
        assert result.exit_code == 1
        assert "Error:" in result.output
        assert "Traceback" not in result.output

    # --- Pydantic ValidationError handling (closes #34) ---
    #
    # Same pattern as the malformed-YAML tests above, exercised at all four
    # load_config() call sites. The reproducer is a config that parses as
    # valid YAML but fails AppConfig's top-level Pydantic validation —
    # AppConfig declares `extra="forbid"`, so an unknown top-level key
    # triggers a ValidationError reliably regardless of which fields the
    # config sets.

    _BAD_VALIDATION_CONFIG = (
        "schema_version: 1\n"
        "connection:\n"
        "  host: 1.2.3.4\n"
        "modules:\n"
        "  filestation: {}\n"
        "totally_unknown_top_level_field: oops\n"
    )

    def test_serve_validation_error_clean_error(self, tmp_path: Path) -> None:
        """serve with a Pydantic-invalid config exits 1 with no traceback."""
        config_file = tmp_path / "bad.yaml"
        config_file.write_text(self._BAD_VALIDATION_CONFIG)

        runner = CliRunner()
        result = runner.invoke(main, ["serve", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error: Configuration validation failed" in result.output
        assert "totally_unknown_top_level_field" in result.output
        assert "Traceback" not in result.output

    def test_check_validation_error_clean_error(self, tmp_path: Path) -> None:
        """check with a Pydantic-invalid config exits 1 with no traceback."""
        config_file = tmp_path / "bad.yaml"
        config_file.write_text(self._BAD_VALIDATION_CONFIG)

        runner = CliRunner()
        result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error: Configuration validation failed" in result.output
        assert "totally_unknown_top_level_field" in result.output
        assert "Traceback" not in result.output

    def test_setup_validation_error_clean_error(self, tmp_path: Path) -> None:
        """setup -c with a Pydantic-invalid config exits 1 with no traceback."""
        config_file = tmp_path / "bad.yaml"
        config_file.write_text(self._BAD_VALIDATION_CONFIG)

        runner = CliRunner()
        result = runner.invoke(main, ["setup", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error: Configuration validation failed" in result.output
        assert "totally_unknown_top_level_field" in result.output
        assert "Traceback" not in result.output

    def test_setup_discovery_validation_error_clean_error(self, tmp_path: Path) -> None:
        """setup (no -c) discovery path: Pydantic-invalid config exits cleanly."""
        config_file = tmp_path / "discovered.yaml"
        config_file.write_text(self._BAD_VALIDATION_CONFIG)

        runner = CliRunner()
        result = runner.invoke(main, ["setup"], env={"MCP_SYNOLOGY_CONFIG": str(config_file)})
        assert result.exit_code == 1
        assert "Error: Configuration validation failed" in result.output
        assert "totally_unknown_top_level_field" in result.output
        assert "Traceback" not in result.output

    def test_short_config_flag_serve(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["serve", "-c", "/nonexistent/config.yaml"])
        assert result.exit_code != 0

    def test_short_config_flag_check(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["check", "-c", "/nonexistent/config.yaml"])
        assert result.exit_code != 0


@pytest.mark.parametrize("command", ["serve", "check", "setup"])
@pytest.mark.parametrize("content", ["some-text\n", "- x\n", "12345678\n"])
def test_non_mapping_config_reports_clean_error(tmp_path: Path, command: str, content: str) -> None:
    config_file = tmp_path / "bad.yaml"
    config_file.write_text(content)
    result = CliRunner().invoke(main, [command, "--config", str(config_file)])
    assert result.exit_code == 1
    assert "YAML mapping" in result.output
    assert not isinstance(result.exception, TypeError)


class TestSetupList:
    def test_list_no_configs(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("mcp_synology.cli.setup.folder._CONFIG_DIR", tmp_path / "nonexistent"):
            result = runner.invoke(main, ["setup", "--list"])
        assert result.exit_code == 0
        assert "No configurations found" in result.output

    def test_list_with_configs(self, tmp_path: Path) -> None:
        config_file = tmp_path / "my-nas.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: my-nas\n"
            "alias: HomeNAS\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with patch("mcp_synology.cli.setup.folder._CONFIG_DIR", tmp_path):
            result = runner.invoke(main, ["setup", "--list"])
        assert result.exit_code == 0
        assert "my-nas.yaml" in result.output
        assert "HomeNAS" in result.output
        assert "192.168.1.100" in result.output

    def test_list_short_flag(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("mcp_synology.cli.setup.folder._CONFIG_DIR", tmp_path / "nonexistent"):
            result = runner.invoke(main, ["setup", "-l"])
        assert result.exit_code == 0
        assert "No configurations found" in result.output

    def test_list_empty_directory(self, tmp_path: Path) -> None:
        """Config dir exists but has no .yaml files."""
        runner = CliRunner()
        with patch("mcp_synology.cli.setup.folder._CONFIG_DIR", tmp_path):
            result = runner.invoke(main, ["setup", "--list"])
        assert result.exit_code == 0
        assert "No configurations found" in result.output

    def test_list_with_unparseable_config(self, tmp_path: Path) -> None:
        """Gracefully handle a config file that can't be parsed."""
        bad_file = tmp_path / "broken.yaml"
        bad_file.write_text("{{{{invalid yaml")
        runner = CliRunner()
        with patch("mcp_synology.cli.setup.folder._CONFIG_DIR", tmp_path):
            result = runner.invoke(main, ["setup", "--list"])
        assert result.exit_code == 0
        assert "broken.yaml" in result.output
        assert "could not parse" in result.output

    def test_list_multiple_configs(self, tmp_path: Path) -> None:
        """Multiple config files are listed."""
        for name, host in [("nas-a.yaml", "10.0.0.1"), ("nas-b.yaml", "10.0.0.2")]:
            (tmp_path / name).write_text(
                f"schema_version: 1\nconnection:\n  host: {host}\n"
                "modules:\n  filestation:\n    enabled: true\n"
            )
        runner = CliRunner()
        with patch("mcp_synology.cli.setup.folder._CONFIG_DIR", tmp_path):
            result = runner.invoke(main, ["setup", "--list"])
        assert "nas-a.yaml" in result.output
        assert "nas-b.yaml" in result.output
        assert "10.0.0.1" in result.output
        assert "10.0.0.2" in result.output


class TestSetupInteractive:
    def test_interactive_setup_creates_config(self, tmp_path: Path) -> None:
        """When no config file exists, interactive mode prompts and writes a file."""
        runner = CliRunner()
        config_dir = tmp_path / "config"

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }

        connect_result = Login(hostname="MyNAS")

        # Input order: host, https(n), permission(read), alias(""),
        # username, password, hostname-confirm(y)
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=connect_result)
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = runner.invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\n\nadmin\npassword\ny\n",
            )

        assert "Let's create one" in result.output
        assert result.exit_code == 0
        assert (config_dir / "192-168-1-50.yaml").exists()

    def test_interactive_setup_asks_again_for_a_bad_alias(self, tmp_path: Path) -> None:
        """QA round 1 on #541: it wrote a config that then refused to load."""
        config_dir = tmp_path / "config"
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in",
                AsyncMock(return_value=Login()),
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = CliRunner().invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\nx\x1by\nOffice\nadmin\npassword\n",
            )
        assert result.exit_code == 0, result.output
        assert "That alias has a control character" in result.output
        written = (config_dir / "192-168-1-50.yaml").read_text()
        assert "alias: Office" in written

    def test_interactive_setup_doesnt_offer_a_bad_hostname(self, tmp_path: Path) -> None:
        """QA round 1 on #541: taking the offer wrote a config that then refused to load."""
        config_dir = tmp_path / "config"
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in",
                AsyncMock(return_value=Login(hostname="x\x1by")),
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = CliRunner().invoke(
                main, ["setup"], input="192.168.1.50\nn\n\nread\n\nadmin\npassword\n"
            )
        assert result.exit_code == 0, result.output
        assert "Use as alias" not in result.output

    def test_interactive_setup_aborts_on_overwrite_decline(self, tmp_path: Path) -> None:
        """If config file exists and user declines overwrite, abort."""
        runner = CliRunner()
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "192-168-1-50.yaml").write_text("old\n")

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }

        connect_result = Login()

        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=connect_result)
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = runner.invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\n\nadmin\npassword\nn\n",
            )

        assert "Aborted" in result.output

    FINGERPRINT = "ab" * 32

    def _https_setup(self, tmp_path: Path, answers: str, probe: Any) -> tuple[Any, dict[str, Any]]:
        """Interactive setup over HTTPS: host, https (y), port, permission, alias, then
        ``answers`` (the certificate's questions), username, password (#577)."""
        config_dir = tmp_path / "config"
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        probe_mock = probe if callable(probe) and not isinstance(probe, Probe) else None
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in",
                AsyncMock(return_value=Login()),
            ),
            patch(
                "mcp_synology.cli.setup.certificate._probe_certificate",
                side_effect=probe_mock,
                return_value=None if probe_mock else probe,
            ) as probed,
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = CliRunner().invoke(
                main,
                ["setup"],
                input=f"nas.local\ny\n\nwrite\nMyNAS\n{answers}admin\npassword\n",
            )
        assert result.exit_code == 0, result.output
        probed.assert_called_once_with("nas.local", 5001)
        import yaml

        return result, yaml.safe_load((config_dir / "nas.yaml").read_text())["connection"]

    def test_a_certificate_that_verifies_keeps_verification_on(self, tmp_path: Path) -> None:
        result, connection = self._https_setup(tmp_path, "", Probe(True, self.FINGERPRINT))
        assert connection == {"host": "nas.local", "https": True}
        assert "verification stays on" in result.output
        assert "Trust this certificate?" not in result.output

    def test_a_self_signed_certificate_is_shown_and_pinned_by_default(self, tmp_path: Path) -> None:
        """Enter at "Trust this certificate?" pins it: the fingerprint as openssl writes it,
        and the SSH command that shows the NAS's own (#577)."""
        probe = Probe(False, self.FINGERPRINT, "self-signed certificate", dsm_own=18)
        result, connection = self._https_setup(tmp_path, "\n", probe)
        shown = ":".join(["AB"] * 32)
        assert connection == {"host": "nas.local", "https": True, "tls_fingerprint": shown}
        assert "It doesn't verify (self-signed certificate)" in result.output
        assert f"    {shown}\n" in result.output
        assert "openssl s_client -connect localhost:5001 " in result.output
        assert "Trust this certificate? [Y/n]" in result.output
        assert "verify_ssl" not in connection

    def test_a_ca_file_instead(self, tmp_path: Path) -> None:
        import certifi

        probe = Probe(False, self.FINGERPRINT, "self-signed certificate", dsm_own=18)
        _, connection = self._https_setup(tmp_path, f"n\n{certifi.where()}\n", probe)
        assert connection["tls_ca_file"] == os.path.abspath(certifi.where())
        assert "tls_fingerprint" not in connection

    @pytest.mark.parametrize(
        ("content", "said"),
        [(None, "isn't a file"), ("not a certificate\n", "has no CA certificate")],
    )
    def test_a_ca_file_that_cant_be_used_is_asked_again(
        self, tmp_path: Path, content: str | None, said: str
    ) -> None:
        ca = tmp_path / "ca.pem"
        if content is not None:
            ca.write_text(content)
        probe = Probe(False, self.FINGERPRINT, "self-signed certificate", dsm_own=18)
        result, connection = self._https_setup(tmp_path, f"n\n{ca}\ny\n", probe)
        assert said in result.output
        assert "not a certificate" not in result.output.replace(said, "")
        assert result.output.count("Trust this certificate?") == 2
        assert "tls_ca_file" not in connection

    def test_dsms_default_certificate(self, tmp_path: Path) -> None:
        """Signed by the CA the NAS makes for itself and doesn't send (#895): worded as DSM's
        own, with the yearly renewal, and the caveat that a CA's certificate fails so too."""
        probe = Probe(False, self.FINGERPRINT, "unable to get local issuer certificate", dsm_own=20)
        result, connection = self._https_setup(tmp_path, "\n", probe)
        out = " ".join(result.output.split())
        assert (
            "It doesn't verify (unable to get local issuer certificate): expected for DSM's own "
            "certificate, signed by a CA the NAS makes for itself"
        ) in out
        assert "such as a private CA or a proxy's" in out
        assert "sends without its CA's intermediate" in out
        assert "DSM replaces its own certificate every year" in out
        assert connection["tls_fingerprint"] == ":".join(["AB"] * 32)

    def test_neither_dsms_own_nor_another_name(self, tmp_path: Path) -> None:
        """An expired certificate, say: not called DSM's own."""
        probe = Probe(False, self.FINGERPRINT, "certificate has expired")
        result, connection = self._https_setup(tmp_path, "y\n", probe)
        out = " ".join(result.output.split())
        assert "It doesn't verify (certificate has expired)." in out
        assert "DSM's own" not in out
        assert "DSM replaces its own certificate every year" not in out
        assert connection["tls_fingerprint"] == ":".join(["AB"] * 32)

    def test_trusted_but_for_another_name(self, tmp_path: Path) -> None:
        probe = Probe(False, self.FINGERPRINT, "Hostname mismatch", other_name=True)
        result, connection = self._https_setup(tmp_path, "y\n", probe)
        out = " ".join(result.output.split())
        assert "a CA this machine trusts signed it, but not for nas.local" in out
        assert "run setup again with that name" in out
        assert "openssl s_client -connect localhost:5001 " in out
        assert "DSM's own" not in out
        assert connection["tls_fingerprint"] == ":".join(["AB"] * 32)

    def test_verification_off_only_when_confirmed(self, tmp_path: Path) -> None:
        probe = Probe(False, self.FINGERPRINT, "self-signed certificate", dsm_own=18)
        result, connection = self._https_setup(tmp_path, "n\n\ny\n", probe)
        assert connection["verify_ssl"] is False
        assert "would get your password. [y/N]" in result.output

    def test_declining_both_asks_again(self, tmp_path: Path) -> None:
        probe = Probe(False, self.FINGERPRINT, "self-signed certificate", dsm_own=18)
        result, connection = self._https_setup(tmp_path, "n\n\nn\ny\n", probe)
        assert result.output.count("Trust this certificate?") == 2
        assert connection["tls_fingerprint"] == ":".join(["AB"] * 32)

    def test_no_connection_keeps_verification_on(self, tmp_path: Path) -> None:
        def refused(*_: Any) -> Probe:
            raise ConnectionRefusedError(111, "Connection refused")

        result, connection = self._https_setup(tmp_path, "", refused)
        assert connection == {"host": "nas.local", "https": True}
        assert "Couldn't read its certificate (ConnectionRefusedError: Connection refused)" in (
            result.output
        )

    @pytest.mark.parametrize(("answer", "https"), [("", True), ("n", False)])
    def test_interactive_setup_defaults_to_https(
        self, tmp_path: Path, answer: str, https: bool
    ) -> None:
        """#193: pressing Enter at "Use HTTPS?" picks HTTPS, and only then is the
        certificate question explained; choosing plain HTTP says what that exposes."""
        runner = CliRunner()
        config_dir = tmp_path / "config"
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in",
                AsyncMock(return_value=Login()),
            ),
            patch(
                "mcp_synology.cli.setup.certificate._probe_certificate",
                return_value=Probe(False, "ab" * 32, "self-signed certificate", dsm_own=18),
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            # host, https(answer), permission, alias(""), [trust it (default)], user, pass
            verify = "\n" if https else ""
            result = runner.invoke(
                main,
                ["setup"],
                input=f"nas.local\n{answer}\n\nread\n\n{verify}admin\npassword\n",
            )
        assert result.exit_code == 0, result.output
        import yaml

        data = yaml.safe_load((config_dir / "nas.yaml").read_text())
        assert data["connection"].get("https", False) is https
        assert "Use HTTPS? [Y/n]" in result.output
        if https:
            assert "DSM's own certificate" in result.output  # the verify question is explained
            assert "cross the network unencrypted" not in result.output
        else:
            assert "cross the network unencrypted" in result.output
            assert "docs/https.md" in result.output
            assert "DSM's own certificate" not in result.output

    def test_interactive_setup_keyring_failure(self, tmp_path: Path) -> None:
        """With no keyring, the config is still written: the variables need it (#481)."""
        runner = CliRunner()
        config_dir = tmp_path / "config"

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }

        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.core.auth.no_keyring_here", return_value=True),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=False),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = runner.invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\n\nadmin\npassword\n",
            )

        assert result.exit_code == 0
        written = config_dir / "192-168-1-50.yaml"
        assert written.exists()
        assert f"test it: mcp-synology check --config {written}" in result.output
        assert "Connecting to NAS" not in result.output

    def test_interactive_setup_login_failure(self, tmp_path: Path) -> None:
        """When login fails, don't write a config file."""
        runner = CliRunner()
        config_dir = tmp_path / "config"

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }

        connect_result = None

        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=connect_result)
            ),
            patch.dict(os.environ, clean_env, clear=True),
        ):
            result = runner.invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\n\nadmin\npassword\n",
            )

        assert result.exit_code == 1
        assert "Nothing was changed." in result.output
        assert not (config_dir / "192-168-1-50.yaml").exists()


class TestSetupWithConfig:
    def test_setup_with_existing_config(self, tmp_path: Path) -> None:
        """Setup with --config uses the credential flow, not interactive."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test-nas\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.setup.credentials._store_keyring", return_value=True),
            patch("mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=Login())),
        ):
            result = runner.invoke(
                main,
                ["setup", "-c", str(config_file)],
                input="admin\npassword\n",
            )

        assert "Setting up credentials" in result.output
        assert "test-nas" in result.output

    def test_setup_with_config_shows_display_name(self, tmp_path: Path) -> None:
        """Setup shows alias in output when available."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test-nas\n"
            "alias: My NAS\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.setup.credentials._store_keyring", return_value=True),
            patch("mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=Login())),
        ):
            result = runner.invoke(
                main,
                ["setup", "-c", str(config_file)],
                input="admin\npassword\n",
            )

        assert "My NAS" in result.output


class TestStoreKeyring:
    def test_store_keyring_success(self) -> None:
        from mcp_synology.cli.setup.keyring_entry import _store_keyring

        mock_kr = MagicMock()
        held: dict[str, str] = {}
        mock_kr.get_password.side_effect = lambda _service, key: held.get(key)
        mock_kr.set_password.side_effect = lambda _service, key, value: held.update({key: value})
        # keyring is imported inside the function, so mock at the import target
        with patch.dict("sys.modules", {"keyring": mock_kr}):
            result = _store_keyring("mcp-synology/test", "admin", "secret", "nas", 5000)

        assert result is True
        assert mock_kr.set_password.call_count == 3

    def test_store_keyring_failure(self) -> None:
        from mcp_synology.cli.setup.keyring_entry import _store_keyring

        mock_kr = MagicMock()
        mock_kr.set_password.side_effect = OSError("No backend")
        mock_errors = MagicMock()
        mock_errors.KeyringError = type("KeyringError", (Exception,), {})
        with patch.dict("sys.modules", {"keyring": mock_kr, "keyring.errors": mock_errors}):
            result = _store_keyring("mcp-synology/test", "admin", "secret", "nas", 5000)

        assert result is False


class TestEmitClaudeDesktopSnippet:
    def test_snippet_includes_dbus_on_linux(self, tmp_path: Path) -> None:
        """Interactive setup on Linux includes DBUS in the Claude Desktop snippet."""
        runner = CliRunner()
        config_dir = tmp_path / "config"

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }
        clean_env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/run/user/1000/bus"

        connect_result = Login()

        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=connect_result)
            ),
            patch.dict(os.environ, clean_env, clear=True),
            patch("sys.platform", "linux"),
        ):
            result = runner.invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\n\nadmin\npassword\n",
            )

        assert result.exit_code == 0
        assert "DBUS_SESSION_BUS_ADDRESS" in result.output

    def test_snippet_no_dbus_on_macos(self, tmp_path: Path) -> None:
        """On non-Linux, no DBUS env var in the snippet."""
        runner = CliRunner()
        config_dir = tmp_path / "config"

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }

        connect_result = Login()

        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            ),
            patch("mcp_synology.cli.setup.interactive._store_keyring", return_value=True),
            patch(
                "mcp_synology.cli.setup.credentials.log_in", AsyncMock(return_value=connect_result)
            ),
            patch.dict(os.environ, clean_env, clear=True),
            patch("sys.platform", "darwin"),
        ):
            result = runner.invoke(
                main,
                ["setup"],
                input="192.168.1.50\nn\n\nread\n\nadmin\npassword\n",
            )

        assert result.exit_code == 0
        assert "DBUS_SESSION_BUS_ADDRESS" not in result.output


def _closed_port() -> int:
    """A local port with nothing listening on it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


def _check_config(tmp_path: Path, port: int, *, https: bool = False) -> Path:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "schema_version: 1\n"
        "connection:\n"
        "  host: 127.0.0.1\n"
        f"  port: {port}\n"
        f"  https: {'true' if https else 'false'}\n"
        "  timeout: 5\n"
        "auth:\n"
        "  username: x\n"
        "  password: y\n"
        "modules:\n"
        "  filestation:\n"
        "    enabled: true\n"
    )
    return config_file


@pytest.fixture
def self_signed_tls_port(tmp_path: Path) -> Iterator[int]:
    """A real local TLS server with a self-signed certificate: unlike a stock NAS's (signed by a
    CA the NAS doesn't send, #895), but no CA here trusts either."""
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert_file, key_file)

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.2)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            with contextlib.suppress(OSError), ctx.wrap_socket(conn, server_side=True):
                pass  # the client rejects the certificate during the handshake

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        thread.join()
        listener.close()


class TestCheckConnectionFailures:
    """#191: an unreachable NAS is a red error line and exit 1, never an httpx traceback."""

    def test_closed_port(self, tmp_path: Path) -> None:
        port = _closed_port()
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, port))])
        assert result.exit_code == 1, result.output
        assert f"Error: Can't connect to http://127.0.0.1:{port}: ConnectError" in result.output
        assert "Check the host, port and https settings." in result.output
        assert "Traceback" not in result.output
        assert not isinstance(result.exception, httpx.HTTPError)

    def test_tls_verification_failure(self, tmp_path: Path, self_signed_tls_port: int) -> None:
        config = _check_config(tmp_path, self_signed_tls_port, https=True)
        result = CliRunner().invoke(main, ["check", "-c", str(config)])
        assert result.exit_code == 1, result.output
        assert "Error: TLS certificate verification failed for 127.0.0.1" in result.output
        assert "CERTIFICATE_VERIFY_FAILED" in result.output
        assert "connection.tls_fingerprint" in result.output  # setup pins it (#577)
        assert "verify_ssl: false" not in result.output
        assert "Traceback" not in result.output

    @respx.mock
    def test_timeout_with_empty_message_names_the_error(self, tmp_path: Path) -> None:
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").mock(
            side_effect=httpx.ConnectTimeout("")
        )
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, 5000))])
        assert result.exit_code == 1, result.output
        assert "Can't connect to http://127.0.0.1:5000: ConnectTimeout." in result.output

    @pytest.mark.parametrize(
        ("raised", "line"),
        [
            (httpx.ReadError("connection reset"),
             "http://127.0.0.1:5000 accepted the connection but dropped it (ReadError: connection "
             "reset). The NAS may be busy or restarting: try again shortly."),
            (httpx.ReadTimeout(""),
             "http://127.0.0.1:5000 accepted the connection but didn't answer in time "
             "(ReadTimeout). The NAS may be busy: try again shortly, or raise connection.timeout."),
        ],
    )  # fmt: skip
    @respx.mock
    def test_failure_during_login_is_reported_the_same_way(
        self, tmp_path: Path, raised: Exception, line: str
    ) -> None:
        """A busy NAS that connected isn't "can't connect": the setting advice was wrong
        (#254), the same split as the server's first-connection error."""
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").mock(
            return_value=httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "SYNO.API.Auth": {"path": "entry.cgi", "minVersion": 1, "maxVersion": 7}
                    },
                },
            )
        )
        respx.post("http://127.0.0.1:5000/webapi/entry.cgi").mock(side_effect=raised)
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, 5000))])
        assert result.exit_code == 1, result.output
        assert f"Error: {line}" in " ".join(result.output.split())
        assert "Can't connect" not in result.output and "Traceback" not in result.output

    @pytest.mark.parametrize("status", [404, 500])
    @respx.mock
    def test_http_error_status_is_not_dsm(self, tmp_path: Path, status: int) -> None:
        """A wrong host or port often reaches another web server (QA R1 on #210)."""
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").mock(
            return_value=httpx.Response(status, text="<html>nope</html>")
        )
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, 5000))])
        assert result.exit_code == 1, result.output
        assert (
            f"Error: http://127.0.0.1:5000 answered HTTP {status}, not a DSM API response. "
            "Is this a Synology DSM address? Check the host, port and https settings."
        ) in result.output
        assert "Plain HTTP" not in result.output
        assert "Traceback" not in result.output
        assert not isinstance(result.exception, httpx.HTTPError)

    @respx.mock
    def test_a_url_length_limit_is_the_proxys(self, tmp_path: Path) -> None:
        """#929: the API list is the first request a low limit refuses. It isn't a wrong port."""
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").respond(414, text="<html>x</html>")
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, 5000))])
        assert result.exit_code == 1, result.output
        assert (
            "Error: http://127.0.0.1:5000 answered HTTP 414 (Request-URI Too Large). Something in "
            "front of the NAS (a reverse proxy) refused this short request: check its URL length "
            "limit.\n"
        ) in result.output
        assert "host, port" not in result.output

    @respx.mock
    def test_http_400_over_plain_http_suggests_https(self, tmp_path: Path) -> None:
        """DSM's nginx answers plain HTTP on its HTTPS port (5001) with 400."""
        respx.get("http://127.0.0.1:5001/webapi/query.cgi").mock(
            return_value=httpx.Response(400, text="The plain HTTP request was sent to HTTPS port")
        )
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, 5001))])
        assert result.exit_code == 1, result.output
        assert "answered HTTP 400, not a DSM API response." in result.output
        assert "is https: true needed?" in result.output

    @respx.mock
    def test_html_page_is_not_dsm(self, tmp_path: Path) -> None:
        """A 200 HTML page (e.g. a router login) isn't JSON."""
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").mock(
            return_value=httpx.Response(200, text="<html><title>Router login</title></html>")
        )
        result = CliRunner().invoke(main, ["check", "-c", str(_check_config(tmp_path, 5000))])
        assert result.exit_code == 1, result.output
        assert (
            "Error: http://127.0.0.1:5000 didn't return a DSM API response (not JSON). "
            "Is this a Synology DSM address?"
        ) in result.output
        assert "Traceback" not in result.output
        assert "JSONDecodeError" not in result.output

    def test_no_enabled_module_is_reported(self, tmp_path: Path) -> None:
        """#168: check reports a config with every module disabled like any config error."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: false\n"
        )
        result = CliRunner().invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "No module is enabled" in result.output
        assert "Traceback" not in result.output


class TestSetupConnectionFailures:
    """#191: setup connects the same way as check, so it fails the same clean way."""

    def _config(self, port: int) -> Any:
        from mcp_synology.core.config.models import AppConfig

        return AppConfig(
            schema_version=1,
            connection={"host": "127.0.0.1", "port": port, "timeout": 5},
            modules={"filestation": {"enabled": True}},
        )

    def test_log_in_closed_port(self, capsys: pytest.CaptureFixture[str]) -> None:
        port = _closed_port()
        with pytest.raises(SystemExit) as exc:
            asyncio.run(log_in(self._config(port), "x", "y"))
        assert exc.value.code == 1
        assert f"Can't connect to http://127.0.0.1:{port}" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("response", "expected"),
        [
            (httpx.Response(404, text="nope"), "answered HTTP 404, not a DSM API response."),
            (httpx.Response(200, text="<html></html>"), "didn't return a DSM API response"),
            # #929: a proxy's limit, not a wrong port.
            (httpx.Response(414, text="x"), "answered HTTP 414 (Request-URI Too Large). Something"),
        ],
    )
    @respx.mock
    def test_server_that_is_not_dsm(
        self,
        capsys: pytest.CaptureFixture[str],
        response: httpx.Response,
        expected: str,
    ) -> None:
        """QA R1 on #210: setup reports a non-DSM server cleanly."""
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").mock(return_value=response)
        with pytest.raises(SystemExit) as exc:
            asyncio.run(log_in(self._config(5000), "x", "y"))
        assert exc.value.code == 1
        err = capsys.readouterr().err
        assert f"Error: http://127.0.0.1:5000 {expected}" in err
        too_long = response.status_code == 414
        assert ("Is this a Synology DSM address?" in err) is not too_long
        assert ("check its URL length limit." in err) is too_long

    @pytest.mark.parametrize("with_config", [False, True])
    @respx.mock
    def test_a_dsm_error_to_the_api_list_query(self, tmp_path: Path, with_config: bool) -> None:
        """#930: DSM answering the first request, the API list, with an error code ended setup
        in an ApiNotFoundError traceback. It's reported as check reports it, nothing is sent
        after it, and nothing is written."""
        respx.get("http://127.0.0.1:5000/webapi/query.cgi").respond(
            200, json={"success": False, "error": {"code": 102}}
        )
        entry = respx.route(path__startswith="/webapi/entry.cgi")
        config_dir = tmp_path / "config"
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\nconnection:\n  host: 127.0.0.1\n  port: 5000\n"
            "modules:\n  filestation: {}\n"
        )
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        stores = [
            patch(f"mcp_synology.cli.setup.{m}._store_keyring", return_value=True)
            for m in ("interactive", "credentials")
        ]
        # Interactive setup finds no config to offer; --config names its own.
        discover = (
            contextlib.nullcontext()
            if with_config
            else patch(
                "mcp_synology.core.config.loading.discover_config_path",
                side_effect=FileNotFoundError,
            )
        )
        with (
            patch("mcp_synology.cli.setup.folder._CONFIG_DIR", config_dir),
            discover,
            patch("mcp_synology.core.auth.no_keyring_here", return_value=False),
            stores[0] as interactive_store,
            stores[1] as credentials_store,
            patch.dict(os.environ, clean_env, clear=True),
        ):
            if with_config:
                args, answers = ["setup", "-c", str(config_file)], "admin\npassword\n"
            else:
                # host, https (n), port (5000), permission, alias, username, password
                args, answers = ["setup"], "127.0.0.1\nn\n\nread\n\nadmin\npassword\n"
            result = CliRunner().invoke(main, args, input=answers)
        assert result.exit_code == 1, result.output
        # DSM's own message, on stderr, and no login tried after it.
        assert "Error: DSM API query failed: API does not exist\n" in result.stderr
        assert "Login failed" not in result.output
        assert result.output.rstrip().endswith("Nothing was changed."), result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert not entry.called
        assert not interactive_store.called and not credentials_store.called
        assert not config_dir.exists()


class TestCheckCommand:
    def test_check_reports_an_update_before_the_login(self, tmp_path: Path) -> None:
        # Someone running check because logins fail may be on an old version (#314).
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\nconnection:\n  host: nas\nmodules:\n  filestation: {}\n"
        )
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.check.asyncio.run", side_effect=SystemExit(1)),
            patch(
                "mcp_synology.cli.version._check_and_describe_update",
                return_value="A new version of mcp-synology is available: 9.9.9",
            ),
        ):
            result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 1
        assert result.output.index("9.9.9") < result.output.index("Checking credentials")

    @pytest.mark.parametrize("error", [OSError("offline"), TypeError("bad state")])
    def test_check_survives_a_failing_update_check(self, tmp_path: Path, error: Exception) -> None:
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\nconnection:\n  host: nas\nmodules:\n  filestation: {}\n"
        )
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.check.asyncio.run", return_value=None),
            patch("mcp_synology.cli.version._check_and_describe_update", side_effect=error),
        ):
            result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 0
        assert "Checking credentials" in result.output

    def test_check_with_valid_config(self, tmp_path: Path) -> None:
        """Check command loads config and attempts login."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test-nas\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with patch("mcp_synology.cli.check.asyncio.run", return_value=None):
            result = runner.invoke(main, ["check", "-c", str(config_file)])

        assert "Checking credentials" in result.output
        assert "test-nas" in result.output

    def test_check_uses_display_name(self, tmp_path: Path) -> None:
        """Check shows alias when available."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "alias: My Server\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with patch("mcp_synology.cli.check.asyncio.run", return_value=None):
            result = runner.invoke(main, ["check", "-c", str(config_file)])

        assert "My Server" in result.output

    def test_check_prints_config_notices(self, tmp_path: Path) -> None:
        """check names misspelled settings and modules, not only serve's log."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
            "    settings:\n"
            "      allowed_local_path: [/tmp]\n"
            "  downloadstaton:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with patch("mcp_synology.cli.check.asyncio.run", return_value=None):
            result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert "Warning: Unknown setting 'allowed_local_path'" in result.output
        assert "Warning: Unknown module 'downloadstaton'" in result.output

    def test_check_refuses_a_misspelled_module_key(self, tmp_path: Path) -> None:
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    permision: write\n"
        )
        runner = CliRunner()
        result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "modules.filestation.permision" in result.output


class TestEnvVarMode:
    def test_serve_env_var_mode(self) -> None:
        """When SYNOLOGY_HOST is set and no config file, synthesize config."""
        from mcp_synology.core.config.loading import _synthesize_env_config

        env = {"SYNOLOGY_HOST": "10.0.0.5"}
        with patch.dict(os.environ, env, clear=False):
            config = _synthesize_env_config()

        assert config is not None
        assert config.connection is not None
        assert config.connection.host == "10.0.0.5"
        assert config.instance_id == "10-0-0-5"
        assert config.modules["filestation"].permission == "read"

    def test_no_env_var_returns_none(self) -> None:
        from mcp_synology.core.config.loading import _synthesize_env_config

        clean_env: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")
        }
        with patch.dict(os.environ, clean_env, clear=True):
            config = _synthesize_env_config()

        assert config is None

    def test_load_config_falls_back_to_env(self, tmp_path: Path) -> None:
        """load_config falls back to env-var mode when no config file exists."""
        from mcp_synology.core.config.loading import load_config

        env: dict[str, str] = {
            "SYNOLOGY_HOST": "10.0.0.99",
        }
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        clean_env.update(env)

        with patch.dict(os.environ, clean_env, clear=True):
            config = load_config(None)

        assert config is not None
        assert config.connection is not None
        assert config.connection.host == "10.0.0.99"

    def test_load_config_explicit_path_no_fallback(self) -> None:
        """Explicit --config path should not fall back to env-var mode."""
        import pytest

        from mcp_synology.core.config.loading import load_config

        with pytest.raises(FileNotFoundError):
            load_config("/nonexistent/config.yaml")

    def test_env_var_mode_with_port_override(self) -> None:
        """Env vars can override port and https in synthesized config."""
        from mcp_synology.core.config.loading import _synthesize_env_config

        env: dict[str, str] = {
            "SYNOLOGY_HOST": "nas.local",
            "SYNOLOGY_PORT": "5001",
            "SYNOLOGY_HTTPS": "true",
        }
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SYNOLOGY_")}
        clean_env.update(env)

        with patch.dict(os.environ, clean_env, clear=True):
            config = _synthesize_env_config()

        assert config is not None
        assert config.connection is not None
        assert config.connection.port == 5001
        assert config.connection.https is True


class TestAliasField:
    def test_alias_in_config(self) -> None:
        raw: dict[str, Any] = {
            "schema_version": 1,
            "alias": "HomeNAS",
            "connection": {"host": "192.168.1.100"},
            "modules": {"filestation": {"enabled": True}},
        }
        from mcp_synology.core.config.models import AppConfig

        config = AppConfig(**raw)
        assert config.alias == "HomeNAS"
        assert config.display_name == "HomeNAS"

    def test_display_name_falls_back_to_instance_id(self) -> None:
        raw: dict[str, Any] = {
            "schema_version": 1,
            "connection": {"host": "192.168.1.100"},
            "modules": {"filestation": {"enabled": True}},
        }
        from mcp_synology.core.config.models import AppConfig

        config = AppConfig(**raw)
        assert config.alias is None
        assert config.display_name == "192-168-1-100"

    def test_display_name_with_alias_and_instance_id(self) -> None:
        raw: dict[str, Any] = {
            "schema_version": 1,
            "instance_id": "my-nas",
            "alias": "Office NAS",
            "connection": {"host": "10.0.0.1"},
            "modules": {"filestation": {"enabled": True}},
        }
        from mcp_synology.core.config.models import AppConfig

        config = AppConfig(**raw)
        assert config.display_name == "Office NAS"


class TestFetchDsmInfo:
    async def test_fetch_dsm_info_not_in_cache(self) -> None:
        """When SYNO.DSM.Info is not in the API cache, return empty dict."""
        from mcp_synology.core.client import DsmClient

        async with DsmClient(base_url="http://nas:5000") as client:
            result = await client.fetch_dsm_info()
        assert result == {}

    async def test_fetch_dsm_info_in_cache(self) -> None:
        """When SYNO.DSM.Info is available, call getinfo and return data."""
        import respx

        from mcp_synology.core.client import DsmClient
        from mcp_synology.core.state import ApiInfoEntry

        with respx.mock:
            respx.get("http://nas:5000/webapi/entry.cgi").respond(
                json={
                    "success": True,
                    "data": {
                        "model": "DS1618+",
                        "hostname": "MyNAS",
                        "version_string": "DSM 7.1.1-42962 Update 6",
                    },
                }
            )
            async with DsmClient(base_url="http://nas:5000") as client:
                client.apis = ApiCatalog(
                    {
                        "SYNO.DSM.Info": ApiInfoEntry(
                            path="entry.cgi", min_version=1, max_version=2
                        ),
                    }
                )
                result = await client.fetch_dsm_info()

        assert result["hostname"] == "MyNAS"
        assert result["model"] == "DS1618+"


class TestCheckLogin:
    """Tests for cli/check.py:_check_login — the async login validator."""

    @staticmethod
    def _make_fake_client() -> MagicMock:
        fake_client = MagicMock()
        fake_client.__aenter__ = AsyncMock(return_value=fake_client)
        fake_client.__aexit__ = AsyncMock(return_value=None)
        fake_client.query_api_info = AsyncMock(return_value=None)
        fake_client.apis = ApiCatalog({})
        return fake_client

    async def test_check_login_success(self) -> None:
        from mcp_synology.cli.check import _check_login
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock()
        fake_auth.keyring_writes.wait = AsyncMock()  # the host record (#973)
        fake_auth.logout = AsyncMock()

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
        ):
            await _check_login(config)

        fake_auth.login.assert_awaited_once()
        fake_auth.keyring_writes.wait.assert_awaited_once()  # before it reports the record
        fake_auth.logout.assert_awaited_once()

    async def test_check_login_reports_missing_apis_before_the_login(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """check reads the NAS's API list, reports what an enabled module lacks, then logs
        in; the client logs the enabled modules' APIs (#910)."""
        from mcp_synology.cli.check import _check_login
        from mcp_synology.server.registry import module_api_names
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(side_effect=lambda: print("LOGIN", file=sys.stderr))
        fake_auth.keyring_writes.wait = AsyncMock()
        fake_auth.logout = AsyncMock()

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
        ):
            await _check_login(config)

        fake_client.query_api_info.assert_awaited_once_with(module_api_names(config))
        assert "SYNO.FileStation.List" in module_api_names(config)
        err = capsys.readouterr().err
        warning = "Warning: filestation: SYNO.FileStation.List isn't on this NAS"
        assert warning in err
        assert err.index(warning) < err.index("LOGIN")

    async def test_check_login_failure_synology_error(self) -> None:
        import pytest

        from mcp_synology.cli.check import _check_login
        from mcp_synology.core.errors import SynologyError
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(side_effect=SynologyError("bad creds"))

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
            pytest.raises(SystemExit) as exc_info,
        ):
            await _check_login(config)

        assert exc_info.value.code == 1

    async def test_check_login_failure_prints_the_suggestion(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The no-credentials hint moved to the error's suggestion (#232); check still
        prints it."""
        import pytest

        from mcp_synology.cli.check import _check_login
        from mcp_synology.core.errors import AuthenticationError
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(
            side_effect=AuthenticationError("No credentials found.", suggestion="Run setup.")
        )

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
            pytest.raises(SystemExit),
        ):
            await _check_login(config)

        assert "Authentication failed: No credentials found. Run setup." in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("code", "message", "auth", "env", "expected"),
        [
            (
                400,
                "No such account or incorrect password",
                {},
                {},
                "Authentication failed: No such account or incorrect password. Run "
                "'mcp-synology setup --config <your config file>' to store the right password.",
            ),
            (
                400,
                "No such account or incorrect password",
                {"username": "me", "password": "pw"},
                {},
                "Authentication failed: No such account or incorrect password. The password "
                "comes from auth.password in the config file: correct it there ('mcp-synology "
                "setup --config <your config file>' writes only the keyring). If the username "
                "is wrong, it comes from "
                "auth.username in the config file: correct it there.",
            ),
            (
                403,
                "2FA is required and DSM rejected the device token (it may have been removed "
                "or invalidated on the NAS).",
                {"device_id": "cfgtoken"},
                {},
                "The device token comes from auth.device_id in the config file, which "
                "overrides the keyring: remove it there, then run 'mcp-synology setup --config "
                "<your config file>' to sign "
                "in with a new 2FA code.",
            ),
            (
                403,
                "2FA is required and DSM rejected the device token (it may have been removed "
                "or invalidated on the NAS).",
                {},
                {"SYNOLOGY_DEVICE_ID": "envtoken"},
                # check reads the shell's environment (QA round 3 on #461).
                "The device token comes from SYNOLOGY_DEVICE_ID in this shell's environment, "
                "which overrides the keyring",
            ),
            (
                401,
                "Disabled account",
                {},
                {},
                "Authentication failed: Disabled account. This account is disabled in DSM. "
                "Contact your NAS administrator.",
            ),
        ],
        ids=["400-keyring", "400-config", "403-config-token", "403-env-token", "401"],
    )
    async def test_check_login_prints_dsm_s_own_refusal(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
        code: int,
        message: str,
        auth: dict[str, str],
        env: dict[str, str],
        expected: str,
    ) -> None:
        """A refusal's text is about the running server (remembered refusals, restarts,
        run check); check prints DSM's own error, with advice for this run by the code and
        where the credential comes from (QA round 2 on #461 and its pre-QA)."""
        import pytest

        from mcp_synology.cli.check import _check_login
        from mcp_synology.core.auth import LoginRefusals
        from mcp_synology.core.errors import AuthenticationError
        from tests.conftest import make_test_config

        for var in ("SYNOLOGY_USERNAME", "SYNOLOGY_PASSWORD", "SYNOLOGY_DEVICE_ID"):
            monkeypatch.delenv(var, raising=False)
        for var, value in env.items():
            monkeypatch.setenv(var, value)
        from mcp_synology.core.errors import AUTH_ERROR_CODES

        # DSM's own suggestion for the code, as error_from_code gives it.
        dsm = AuthenticationError(message, code=code, suggestion=AUTH_ERROR_CODES[code][1])
        refusal = LoginRefusals().refuse("fp", dsm)
        refusal.__cause__ = dsm
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(side_effect=refusal)

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=self._make_fake_client()),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
            pytest.raises(SystemExit),
        ):
            await _check_login(make_test_config(auth=auth))

        err = " ".join(capsys.readouterr().err.split())
        assert expected in err
        assert "restart" not in err and "mcp-synology check" not in err

    async def test_check_login_http_error_has_a_check_specific_hint(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An HTTP error on login is an authentication failure naming the status, and
        doesn't tell someone running check to run check (QA round 1, #233)."""
        import pytest

        from mcp_synology.cli.check import _check_login
        from mcp_synology.core.errors import DsmHttpError
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(
            side_effect=DsmHttpError(
                "SYNO.API.Auth/login: DSM answered HTTP 502.",
                502,
                suggestion="... run 'mcp-synology check'.",
            )
        )

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
            pytest.raises(SystemExit) as exc_info,
        ):
            await _check_login(config)

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert (
            "Authentication failed: SYNO.API.Auth/login: DSM answered HTTP 502. "
            "Check the NAS, or the proxy in front of it, and try again." in err
        )
        assert "mcp-synology check" not in err

    async def test_check_login_not_a_dsm_reply_is_reported_as_not_dsm(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A login answered by a proxy's page reads as before: not a DSM API response,
        never "run check" inside check (#282)."""
        import pytest

        from mcp_synology.cli.check import _check_login
        from mcp_synology.core.errors import DsmReplyError
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(
            side_effect=DsmReplyError(
                "SYNO.API.Auth/login: the answer wasn't a DSM reply (Content-Type text/html).",
                suggestion="... run 'mcp-synology check'.",
            )
        )

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
            pytest.raises(SystemExit) as exc_info,
        ):
            await _check_login(config)

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "didn't return a DSM API response (not JSON)" in err
        assert "Authentication failed" not in err and "mcp-synology check" not in err

    async def test_check_api_query_failure_exits_cleanly(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A DSM error from the API query (a reachable NAS) is a red line and exit 1,
        and login is never attempted (#191)."""
        import pytest

        from mcp_synology.cli.check import _check_login
        from mcp_synology.core.errors import SynologyError
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_client.query_api_info = AsyncMock(side_effect=SynologyError("Unknown error"))
        fake_auth_cls = MagicMock()

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", fake_auth_cls),
            pytest.raises(SystemExit) as exc_info,
        ):
            await _check_login(config)

        assert exc_info.value.code == 1
        assert "Error: DSM API query failed: Unknown error" in capsys.readouterr().err
        fake_auth_cls.assert_not_called()

    async def test_check_login_failure_oserror(self) -> None:
        import pytest

        from mcp_synology.cli.check import _check_login
        from tests.conftest import make_test_config

        config = make_test_config()
        fake_client = self._make_fake_client()
        fake_auth = MagicMock()
        fake_auth.login = AsyncMock(side_effect=OSError("connection refused"))

        with (
            patch("mcp_synology.core.client.DsmClient", return_value=fake_client),
            patch("mcp_synology.core.auth.AuthManager", return_value=fake_auth),
            pytest.raises(SystemExit) as exc_info,
        ):
            await _check_login(config)

        assert exc_info.value.code == 1

    async def test_check_login_rejects_non_appconfig(self) -> None:
        import pytest

        from mcp_synology.cli.check import _check_login

        with pytest.raises(RuntimeError, match="AppConfig"):
            await _check_login("not a config")

    async def test_check_login_rejects_missing_connection(self) -> None:
        import pytest

        from mcp_synology.cli.check import _check_login
        from tests.conftest import make_test_config

        config = make_test_config()
        config.connection = None  # type: ignore[assignment]

        with pytest.raises(RuntimeError, match="connection"):
            await _check_login(config)

    def test_check_command_invalid_config_exits_nonzero(self, tmp_path: Path) -> None:
        """check with a config that fails schema validation exits 1 with an error."""
        config_file = tmp_path / "wrong_schema.yaml"
        config_file.write_text(
            "schema_version: 999\n"
            "connection:\n"
            "  host: 1.2.3.4\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )

        runner = CliRunner()
        result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error" in result.output

    def test_check_command_malformed_yaml_clean_error(self, tmp_path: Path) -> None:
        """check with a malformed YAML file should exit 1 with a clean Error: line.

        Regression test — a typo or indentation error in the user's config
        used to surface as a raw yaml.ScannerError traceback because
        check.py only caught (FileNotFoundError, ValueError).
        """
        config_file = tmp_path / "malformed.yaml"
        # Unclosed brace — pyyaml raises ScannerError/ParserError
        config_file.write_text("schema_version: 1\nconnection: {host: 1.2.3.4\n")

        runner = CliRunner()
        result = runner.invoke(main, ["check", "-c", str(config_file)])
        assert result.exit_code == 1
        assert "Error:" in result.output
        # The raw traceback leaks "Traceback (most recent call last)"; our
        # clean handler should not.
        assert "Traceback" not in result.output

    def test_check_command_verbose_flag(self, tmp_path: Path) -> None:
        """--verbose enables debug logging early."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test-nas\n"
            "connection:\n"
            "  host: 192.168.1.100\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )
        runner = CliRunner()
        with patch("mcp_synology.cli.check.asyncio.run", return_value=None):
            result = runner.invoke(main, ["check", "-c", str(config_file), "--verbose"])
        assert result.exit_code == 0


class TestMainGroupOptions:
    """Tests for cli/main.py top-level options: --check-update, --auto-upgrade, --revert."""

    @pytest.mark.parametrize(
        ("installer", "command"),
        [
            ("uv", "run `uv tool upgrade mcp-synology`"),
            ("pipx", "run `pipx upgrade mcp-synology`"),
            ("uvx", "restart your MCP client (uvx checks PyPI again once its cached index"),
            (None, "-m pip install -U mcp-synology`"),
        ],
    )
    def test_check_update_with_newer_version(self, installer: str | None, command: str) -> None:
        # The same text as the update notice (#314), for a person: no "mention once".
        runner = CliRunner()
        with (
            patch(
                "mcp_synology.cli.main.refresh_update_check",
                return_value=("9.9.9", False, {}),
            ),
            patch("mcp_synology.cli.version._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.version._detect_installer", return_value=installer),
            patch("mcp_synology.cli.version._uv_managed_env", return_value=False),
        ):
            result = runner.invoke(main, ["--check-update"])

        assert result.exit_code == 0
        assert "A new version of mcp-synology is available: 9.9.9 (running 0.5.0)" in result.output
        assert command in result.output
        assert "Mention this" not in result.output

    def test_check_update_says_security_release(self) -> None:
        runner = CliRunner()
        with (
            patch(
                "mcp_synology.cli.main.refresh_update_check",
                return_value=("9.9.9", True, {"latest_is_security": True}),
            ),
        ):
            result = runner.invoke(main, ["--check-update"])
        assert "A security release of mcp-synology is available: 9.9.9" in result.output

    def test_check_update_no_newer_version(self) -> None:
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.main.refresh_update_check", return_value=(None, False, {})),
            patch("mcp_synology.cli.main._get_current_version", return_value="0.5.0"),
        ):
            result = runner.invoke(main, ["--check-update"])

        assert result.exit_code == 0
        assert "latest version" in result.output

    def test_auto_upgrade_enable(self) -> None:
        runner = CliRunner()
        saved_state: dict[str, Any] = {}

        def _save(state: dict[str, Any]) -> None:
            saved_state.update(state)

        with (
            patch("mcp_synology.cli.version._load_global_state", return_value={}),
            patch("mcp_synology.cli.version._save_global_state", side_effect=_save),
        ):
            result = runner.invoke(main, ["--auto-upgrade", "enable"])

        assert result.exit_code == 0
        assert "enabled" in result.output
        assert saved_state["auto_upgrade"] is True

    def test_auto_upgrade_enable_under_uvx_saves_nothing(self) -> None:
        # uvx has nothing installed to upgrade (#635 pre-QA r2).
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.main.detect_installer", return_value="uvx"),
            patch("mcp_synology.cli.version._detect_installer", return_value="uvx"),
            patch("mcp_synology.cli.version._save_global_state") as save,
        ):
            result = runner.invoke(main, ["--auto-upgrade", "enable"])

        assert result.exit_code == 0
        assert "nothing to auto-upgrade: restart your MCP client" in result.output
        assert "enabled" not in result.output
        save.assert_not_called()

    def test_a_stale_auto_upgrade_flag_does_nothing_under_uvx(self) -> None:
        # A flag a uv tool or pipx copy left in the shared state file (#635 pre-QA r3).
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.main.detect_installer", return_value="uvx"),
            patch(
                "mcp_synology.cli.version._load_global_state", return_value={"auto_upgrade": True}
            ),
            patch("mcp_synology.cli.version._save_global_state"),
            patch("mcp_synology.cli.main.upgrade_to", return_value="99.0.0") as check,
            patch("mcp_synology.cli.main._do_auto_upgrade") as upgrade,
        ):
            runner.invoke(main, ["setup", "--help"])
        check.assert_not_called()
        upgrade.assert_not_called()

    def test_auto_upgrade_disable(self) -> None:
        runner = CliRunner()
        saved_state: dict[str, Any] = {}

        def _save(state: dict[str, Any]) -> None:
            saved_state.update(state)

        with (
            patch("mcp_synology.cli.version._load_global_state", return_value={}),
            patch("mcp_synology.cli.version._save_global_state", side_effect=_save),
        ):
            result = runner.invoke(main, ["--auto-upgrade", "disable"])

        assert result.exit_code == 0
        assert "disabled" in result.output
        assert saved_state["auto_upgrade"] is False

    def test_revert_with_flag_value_uses_previous(self) -> None:
        """--revert=__PREVIOUS__ (the click flag_value form) → _do_revert(None)."""
        runner = CliRunner()
        with patch("mcp_synology.cli.main._do_revert") as do_revert:
            result = runner.invoke(main, ["--revert=__PREVIOUS__"])
        assert result.exit_code == 0
        do_revert.assert_called_once_with(None)

    def test_revert_with_explicit_version(self) -> None:
        """--revert=0.4.1 → _do_revert("0.4.1")."""
        runner = CliRunner()
        with patch("mcp_synology.cli.main._do_revert") as do_revert:
            result = runner.invoke(main, ["--revert=0.4.1"])
        assert result.exit_code == 0
        do_revert.assert_called_once_with("0.4.1")

    def test_no_subcommand_shows_help(self) -> None:
        runner = CliRunner()
        with (
            patch("mcp_synology.cli.version._load_global_state", return_value={}),
            patch("mcp_synology.cli.version._save_global_state"),
            patch("mcp_synology.cli.main._get_current_version", return_value="0.5.0"),
        ):
            result = runner.invoke(main, [])
        assert result.exit_code == 0
        assert "Usage" in result.output

    def test_version_change_recorded_as_previous(self) -> None:
        """When running version differs from last_known, record it as previous."""
        runner = CliRunner()
        saved_state: dict[str, Any] = {}

        def _save(state: dict[str, Any]) -> None:
            saved_state.update(state)

        with (
            patch(
                "mcp_synology.cli.version._load_global_state",
                return_value={"running_version": "0.4.0"},
            ),
            patch("mcp_synology.cli.version._save_global_state", side_effect=_save),
            patch("mcp_synology.cli.main._get_current_version", return_value="0.5.0"),
        ):
            result = runner.invoke(main, [])

        assert result.exit_code == 0
        assert saved_state["previous_version"] == "0.4.0"
        assert saved_state["running_version"] == "0.5.0"

    def test_auto_upgrade_triggers_on_non_serve_subcommand(self, tmp_path: Path) -> None:
        """When auto_upgrade enabled and a non-serve subcommand runs, upgrade fires."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test\n"
            "connection:\n"
            "  host: 1.2.3.4\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )

        runner = CliRunner()
        with (
            patch(
                "mcp_synology.cli.version._load_global_state",
                return_value={"auto_upgrade": True},
            ),
            patch("mcp_synology.cli.version._save_global_state"),
            patch("mcp_synology.cli.main._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.main.upgrade_to", return_value="9.9.9"),
            patch("mcp_synology.cli.main._do_auto_upgrade") as upgrade,
            patch("mcp_synology.cli.check.asyncio.run", return_value=None),
        ):
            runner.invoke(main, ["check", "-c", str(config_file)])

        upgrade.assert_called_once()

    def test_auto_upgrade_skipped_when_no_update(self, tmp_path: Path) -> None:
        """auto_upgrade enabled but no newer version → no upgrade attempt."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test\n"
            "connection:\n"
            "  host: 1.2.3.4\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )

        runner = CliRunner()
        with (
            patch(
                "mcp_synology.cli.version._load_global_state",
                return_value={"auto_upgrade": True},
            ),
            patch("mcp_synology.cli.version._save_global_state"),
            patch("mcp_synology.cli.main._get_current_version", return_value="0.5.0"),
            patch("mcp_synology.cli.main.upgrade_to", return_value=None),
            patch("mcp_synology.cli.main._do_auto_upgrade") as upgrade,
            patch("mcp_synology.cli.check.asyncio.run", return_value=None),
        ):
            runner.invoke(main, ["check", "-c", str(config_file)])

        upgrade.assert_not_called()

    def test_serve_command_uses_create_server_and_runs_stdio(self, tmp_path: Path) -> None:
        """serve loads config, creates server, runs with stdio transport."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "schema_version: 1\n"
            "instance_id: test\n"
            "connection:\n"
            "  host: 1.2.3.4\n"
            "modules:\n"
            "  filestation:\n"
            "    enabled: true\n"
        )

        fake_server = MagicMock()
        runner = CliRunner()
        with (
            patch("mcp_synology.server.create_server", return_value=fake_server) as create,
            patch(
                "mcp_synology.cli.version._load_global_state",
                return_value={},
            ),
            patch("mcp_synology.cli.version._save_global_state"),
            patch("mcp_synology.cli.main._get_current_version", return_value="0.5.0"),
        ):
            result = runner.invoke(main, ["serve", "-c", str(config_file)])

        assert result.exit_code == 0, result.output
        create.assert_called_once()
        fake_server.run.assert_called_once_with(transport="stdio")


class TestCliLogging:
    """Tests for cli/logging_.py — early and config-driven logging setup."""

    @staticmethod
    def _reset_root_logger() -> list[Any]:
        """Snapshot and clear root logger handlers + level for an isolated test.

        Returns the saved state so the test can restore it in a finally block.
        Without this, basicConfig() no-ops when other tests have already
        attached handlers, and assertions on level become non-deterministic.
        """
        import logging

        root = logging.getLogger()
        saved = (root.level, list(root.handlers))
        for h in list(root.handlers):
            root.removeHandler(h)
        return [saved]

    @staticmethod
    def _restore_root_logger(snapshot: list[Any]) -> None:
        import logging

        root = logging.getLogger()
        for h in list(root.handlers):
            root.removeHandler(h)
        level, handlers = snapshot[0]
        root.setLevel(level)
        for h in handlers:
            root.addHandler(h)

    def test_init_early_logging_verbose(self) -> None:
        """--verbose forces DEBUG regardless of env var."""
        import logging

        from mcp_synology.cli.logging_ import _init_early_logging

        snapshot = self._reset_root_logger()
        try:
            with patch.dict(os.environ, {"SYNOLOGY_LOG_LEVEL": "warning"}, clear=False):
                _init_early_logging(verbose=True)
            assert logging.getLogger().level == logging.DEBUG
        finally:
            self._restore_root_logger(snapshot)

    def test_init_early_logging_env_var(self) -> None:
        """SYNOLOGY_LOG_LEVEL env var sets level when not verbose."""
        import logging

        from mcp_synology.cli.logging_ import _init_early_logging

        snapshot = self._reset_root_logger()
        try:
            with patch.dict(os.environ, {"SYNOLOGY_LOG_LEVEL": "warning"}, clear=False):
                _init_early_logging(verbose=False)
            assert logging.getLogger().level == logging.WARNING
        finally:
            self._restore_root_logger(snapshot)

    def test_init_early_logging_default_level(self) -> None:
        """No env var → INFO."""
        import logging

        from mcp_synology.cli.logging_ import _init_early_logging

        snapshot = self._reset_root_logger()
        try:
            clean_env = {k: v for k, v in os.environ.items() if k != "SYNOLOGY_LOG_LEVEL"}
            with patch.dict(os.environ, clean_env, clear=True):
                _init_early_logging(verbose=False)
            assert logging.getLogger().level == logging.INFO
        finally:
            self._restore_root_logger(snapshot)

    def test_configure_logging_with_log_file(self, tmp_path: Path) -> None:
        """log_file argument adds a FileHandler to the root logger."""
        import logging

        from mcp_synology.cli.logging_ import _configure_logging

        snapshot = self._reset_root_logger()
        try:
            log_file = tmp_path / "test.log"
            _configure_logging("debug", str(log_file))

            root = logging.getLogger()
            file_handlers = [
                h
                for h in root.handlers
                if isinstance(h, logging.FileHandler) and Path(h.baseFilename) == log_file
            ]
            assert file_handlers, "expected a FileHandler for the log_file path"
            # Close the file handle on the FileHandler so the underlying file
            # descriptor doesn't leak past tmp_path teardown — _restore_root_logger
            # only detaches handlers, it doesn't close them.
            for h in file_handlers:
                h.close()
        finally:
            self._restore_root_logger(snapshot)

    def test_configure_logging_without_log_file(self) -> None:
        """No log_file → no FileHandler added (only level changes)."""
        import logging

        from mcp_synology.cli.logging_ import _configure_logging

        snapshot = self._reset_root_logger()
        try:
            before = list(logging.getLogger().handlers)
            _configure_logging("info")
            after = list(logging.getLogger().handlers)
            # Same handlers (level may differ but we don't add new ones).
            assert len(after) == len(before)
        finally:
            self._restore_root_logger(snapshot)


class TestVerboseShortFlag:
    """`-v` is `--verbose` on check/setup, as docs/error-codes.md tells users to
    run `mcp-synology check -v`; top-level `-v` stays `--version`."""

    @pytest.mark.parametrize("command", ["check", "setup"])
    def test_subcommand_accepts_dash_v(self, command: str) -> None:
        from click.testing import CliRunner

        from mcp_synology.cli.main import main

        result = CliRunner().invoke(main, [command, "--help"])
        assert "-v, --verbose" in result.output

    def test_top_level_dash_v_is_still_version(self) -> None:
        from click.testing import CliRunner

        from mcp_synology.cli.main import main

        result = CliRunner().invoke(main, ["-v"])
        assert result.exit_code == 0
        assert "version" in result.output


class TestConfigErrorsHideSecrets:
    """#386: serve, check and setup never print a password from a broken config."""

    @pytest.mark.parametrize(
        "args",
        [["serve", "--config"], ["check", "--config"], ["setup", "--config"]],
        ids=["serve", "check", "setup"],
    )
    @pytest.mark.parametrize(
        "body",
        [
            "auth:\n  username: me\n  password: *Hunter2x\n",  # YAML error
            "instance_id: my_nas\nauth:\n  username: me\n  password: Hunter2x\n",  # <root>
            "connection: {host: nas, pasword: Hunter2x}\n",  # unknown key
        ],
        ids=["yaml", "root", "unknown-key"],
    )
    def test_no_password_in_the_output(self, tmp_path: Path, args: list[str], body: str) -> None:
        path = tmp_path / "c.yaml"
        text = "schema_version: 1\nmodules: {filestation: {enabled: true}}\n" + body
        if "connection" not in body:
            text += "connection: {host: nas}\n"
        path.write_text(text)
        result = CliRunner().invoke(main, [*args, str(path)])
        assert result.exit_code == 1
        assert "Hunter2x" not in result.output
        assert "Error: " in result.output
        if "pasword" in body:  # rejected by the config check, not a later failure
            assert "connection.pasword: Extra inputs are not permitted" in result.output
