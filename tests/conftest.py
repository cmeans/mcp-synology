"""Shared test fixtures."""

from __future__ import annotations

import functools
import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING, Any

from mcp_synology.core.client.catalog import ApiCatalog

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Iterator

import keyring
import pytest
from keyring.backends.null import Keyring as NullKeyring

from mcp_synology.core.client import DsmClient
from mcp_synology.core.config.models import AppConfig
from mcp_synology.core.state import ApiInfoEntry
from tests.personas import ReauthSpy, reauth_spy_on


@pytest.fixture
def _pipe_timeout() -> Iterator[None]:
    """A regression here would wait on the pipe forever: fail instead (QA round 1 on #541)."""

    def fail(*_: object) -> None:
        raise TimeoutError("waited on a named pipe")

    previous = signal.signal(signal.SIGALRM, fail)
    signal.alarm(30)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, previous)


def capped_memory_limit(soft: int, hard: int, unlimited: int) -> int:
    """At most 2 GiB, and never above a limit already in place, such as a developer's own cap,
    since a child can't raise a hard limit, and shouldn't lift a soft one (QA round 3 on #541)."""
    return min(x for x in (soft, hard, 2**31) if x != unlimited)


@pytest.fixture
def run_capped() -> Callable[..., subprocess.CompletedProcess[str]]:
    """Run Python in a child with a soft memory limit of at most 2 GiB, and a time limit.

    For any test that puts an endless source (`/dev/zero`, a pipe nothing writes to) in front of
    the code. In-process, a lost guard read until the kernel killed pytest at 57 GiB, and systemd
    then stopped the whole terminal scope with every session in it (QA round 2 on #541). In a
    child, the same mistake fails the test with a MemoryError or a timeout. (Whether macOS
    enforces the limit isn't known, so there it may be only the timeout.)
    """
    resource = pytest.importorskip("resource")

    def cap() -> None:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = capped_memory_limit(soft, hard, resource.RLIM_INFINITY)
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, *args],
            capture_output=True,
            text=True,
            timeout=60,
            preexec_fn=cap,
        )

    return run


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """vdsm and real-NAS integration tests can't run under pytest-xdist.

    Each worker would boot its own vdsm VM on the same storage directory, and the
    integration tests run in a fixed order (create, copy, ... delete) on fixed paths of a
    real NAS. So under xdist they fail here, before any fixture touches a VM or the NAS.
    Unit tests are fine in parallel (`-n auto`).
    """
    if os.environ.get("PYTEST_XDIST_WORKER") and {"vdsm", "integration"} & {
        m.name for m in item.iter_markers()
    }:
        pytest.fail("vdsm and integration tests can't run under pytest-xdist; drop -n.")


# Made-up APIs some tests send to check the client's own handling, never the server's.
_TEST_ONLY_APIS = frozenset({"SYNO.NonExistent", "SYNO.Nope"})


@pytest.fixture(autouse=True)
def _known_dsm_calls(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a unit test that sends a DSM call `tests/core/dsm_calls.py` doesn't list (#452).

    Whether a call that failed may be sent again (`retryable`) is decided by its method's
    name (`calls.may_repeat`), so a new write whose name reads like a read would be called
    retryable and no test would notice. Listed, each call is checked against `may_repeat`
    (`test_client.py` `TestMayRepeat.test_known_calls`); a new one fails here until it's
    put in READS or WRITES. vdsm and integration tests send whatever a real DSM needs.
    """
    if {"vdsm", "integration"} & {m.name for m in request.node.iter_markers()}:
        yield
        return
    from tests.core.dsm_calls import READS, WRITES

    unknown: set[str] = set()
    mp = request.getfixturevalue("monkeypatch")
    for name in ("request", "request_form_post", "upload_multipart", "download_binary"):
        original = getattr(DsmClient, name)

        def wrap(original: Any = original) -> Any:
            @functools.wraps(original)  # tests that read the source still see it
            async def checked(self: DsmClient, api: str, method: str, *a: Any, **k: Any) -> Any:
                call = f"{api}/{method}"
                if api not in _TEST_ONLY_APIS and call not in READS and call not in WRITES:
                    unknown.add(call)
                return await original(self, api, method, *a, **k)

            return checked

        mp.setattr(DsmClient, name, wrap())
    yield
    if unknown:
        pytest.fail(
            f"DSM calls not in tests/core/dsm_calls.py: {sorted(unknown)}. Add each to READS "
            "if it changes nothing on the NAS, else to WRITES (#452)."
        )


@pytest.fixture(autouse=True)
def _no_real_installer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail a test that would run the real uv or pipx (#934): one whose patch missed the call
    ran `uv tool install` for real, and only the fake home kept it off the developer's copy."""
    from mcp_synology.cli import version

    real = version._run_limited

    def run(cmd: list[str]) -> tuple[int, str]:
        assert cmd[0] not in ("uv", "pipx"), f"a test would run the real installer: {cmd}"
        return real(cmd)

    monkeypatch.setattr(version, "_run_limited", run)


@pytest.fixture(autouse=True)
def _fake_home(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Point the home directory at an empty per-test folder, and the keyring at nothing (#311).

    Without this, tests write the developer's real ~/.local/state/mcp-synology (the
    update-check state), and anything derived from the home path (the LOCAL PATHS
    instructions, the default Downloads folder) depends on where the suite runs.
    `XDG_CONFIG_HOME` is cleared so the Downloads folder isn't read from the real
    user-dirs.dirs. The keyring answers "nothing stored", so a test that doesn't mock it
    never reads the developer's real credentials (the OS keyring isn't under HOME).
    vdsm and integration tests keep the real home and keyring: podman and SSH need them.
    """
    if {"vdsm", "integration"} & {m.name for m in request.node.iter_markers()}:
        return
    home = tmp_path_factory.mktemp("home")
    mp = request.getfixturevalue("monkeypatch")
    mp.setenv("HOME", str(home))
    mp.setenv("USERPROFILE", str(home))  # Path.home() on Windows
    mp.delenv("XDG_CONFIG_HOME", raising=False)
    # A proxy in the developer's shell would add a warning to what tests read (#558).
    for scheme in ("http", "https", "all", "no"):
        mp.delenv(f"{scheme}_proxy", raising=False)
        mp.delenv(f"{scheme.upper()}_PROXY", raising=False)
    previous = keyring.get_keyring()
    keyring.set_keyring(NullKeyring())
    request.addfinalizer(lambda: keyring.set_keyring(previous))
    # A mocked keyring that answers empty is read again after a real wait (#674): none here.
    mp.setattr("mcp_synology.core.auth.KEYRING_REREAD_DELAY", 0.0)

    # The update check (PyPI, GitHub) never reaches the network from a unit test: the
    # server's lifespan starts it (#314). A test that exercises it patches urlopen itself.
    def _no_network(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("network access is disabled in unit tests")

    mp.setattr("mcp_synology.cli.version.urlopen", _no_network)
    # Nor does setup's certificate check (#577): a test that walks through it patches it.
    mp.setattr("mcp_synology.cli.setup.certificate._probe_certificate", _no_network)
    mp.setattr("mcp_synology.cli.check._presented_certificate", lambda *_: None)


BASE_URL = "http://nas:5000"


def make_test_config(**overrides: Any) -> AppConfig:
    """Create a test config with sensible defaults."""
    raw: dict[str, Any] = {
        "schema_version": 1,
        "instance_id": "test",
        "connection": {"host": "nas", "port": 5000},
        "modules": {
            "filestation": {
                "enabled": True,
                "permission": "write",
                "settings": {
                    "hide_recycle_in_listings": False,
                    "file_type_indicator": "emoji",
                    "async_timeout": 120,
                },
            }
        },
    }
    raw.update(overrides)
    return AppConfig(**raw)


def make_client(api_cache: dict[str, ApiInfoEntry] | None = None) -> DsmClient:
    """Build a sync `DsmClient` for tests that don't need the async `mock_client` fixture.

    Pass `api_cache` to seed `client.apis`; omit for an empty cache.
    """
    client = DsmClient(base_url=BASE_URL)
    if api_cache:
        client.apis = ApiCatalog(api_cache)
    return client


def make_minimal_api_cache() -> dict[str, ApiInfoEntry]:
    """Tiny cache for testing version negotiation behavior in isolation.

    Distinct from `make_api_cache()` — this exposes only Auth + List so a test
    can verify behavior on uncached APIs without conftest's full FileStation
    surface getting in the way.
    """
    return {
        "SYNO.API.Auth": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=7),
        "SYNO.FileStation.List": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
    }


def make_api_cache() -> dict[str, ApiInfoEntry]:
    """Create a mock API info cache with File Station APIs."""
    return {
        "SYNO.API.Auth": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=7),
        "SYNO.FileStation.Info": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        # max_version=3 matches DSM 7.x (where #68 surfaced); production code
        # MUST pin to v2 explicitly via `negotiate_version(..., max_version=2)`
        # because v3 reinterprets multi-path semantics and silently breaks
        # comma-joined `path` queries.
        "SYNO.FileStation.List": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=3),
        "SYNO.FileStation.Search": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        "SYNO.FileStation.DirSize": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        "SYNO.FileStation.CreateFolder": ApiInfoEntry(
            path="entry.cgi", min_version=1, max_version=2
        ),
        "SYNO.FileStation.Rename": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        "SYNO.FileStation.CopyMove": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=3),
        "SYNO.FileStation.Delete": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        "SYNO.FileStation.BackgroundTask": ApiInfoEntry(
            path="entry.cgi", min_version=1, max_version=3
        ),
        "SYNO.FileStation.Upload": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        "SYNO.FileStation.Download": ApiInfoEntry(path="entry.cgi", min_version=1, max_version=2),
        # Download Station entries mirror a real query.cgi capture (vdsm DSM
        # 7.2.2 / DS 4.1-5012, see tests/modules/downloadstation/fixtures/).
        # v1 APIs live at their own CGI paths; DS2 APIs live at entry.cgi with
        # requestFormat=JSON. Keep these in sync with a re-capture, never by hand.
        "SYNO.DownloadStation.Task": ApiInfoEntry(
            path="DownloadStation/task.cgi", min_version=1, max_version=3
        ),
        "SYNO.DownloadStation.Statistic": ApiInfoEntry(
            path="DownloadStation/statistic.cgi", min_version=1, max_version=1
        ),
        "SYNO.DownloadStation.Info": ApiInfoEntry(
            path="DownloadStation/info.cgi", min_version=1, max_version=2
        ),
        "SYNO.DownloadStation.Schedule": ApiInfoEntry(
            path="DownloadStation/schedule.cgi", min_version=1, max_version=1
        ),
        "SYNO.DownloadStation2.Task": ApiInfoEntry(
            path="entry.cgi", min_version=1, max_version=2, request_format="JSON"
        ),
        "SYNO.DownloadStation2.Settings.Scheduler": ApiInfoEntry(
            path="entry.cgi", min_version=1, max_version=1, request_format="JSON"
        ),
    }


@pytest.fixture
def mock_config() -> AppConfig:
    """Provide a test config."""
    return make_test_config()


@pytest.fixture
async def mock_client() -> AsyncGenerator[DsmClient, None]:
    """Provide a DsmClient with a mocked API cache."""
    client = DsmClient(base_url=BASE_URL)
    client.apis = ApiCatalog(make_api_cache())
    async with client:
        yield client


@pytest.fixture
def reauth_spy(nas_client: Any) -> Iterator[ReauthSpy]:
    """Record re-auths (and their DSM codes) on ``nas_client``'s AuthManager."""
    _, auth, _, _ = nas_client
    with reauth_spy_on(auth) as spy:
        yield spy


def skip_unless_the_locale_can_encode(value: str) -> None:
    """Skip a test whose file name or environment variable this locale can't hold (#543):
    it would fail before reaching what it tests. CI runs UTF-8, so it never skips there."""
    try:
        os.fsencode(value)
    except UnicodeEncodeError:
        pytest.skip(f"this locale can't encode {value!r}")
