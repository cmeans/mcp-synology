"""get_package against the vdsm captures."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest

from mcp_synology.modules.packages.details import get_package
from mcp_synology.modules.packages.helpers import CUT, constraint, html_lines
from tests.linear_time import assert_linear
from tests.modules.packages.dsm import VERSIONS, Nas, err

if TYPE_CHECKING:
    from collections.abc import Callable


def flat(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("name", ["SynologyPhotos", "synologyphotos", " Synology Photos "])
async def test_an_installed_package(version: str, name: str) -> None:
    text = await Nas(version).run(get_package, package=name)
    assert "ID: SynologyPhotos" in flat(text)
    assert "Update: none" in flat(text)
    assert "Synology Application Service (1.7.0-10453 or later; starting)" in text
    assert "What's new" not in text


async def test_an_update_says_whats_new() -> None:
    text = await Nas("7.2.2").run(get_package, package="SAN Manager")
    assert "Update: version 1.0.12-0338 is available" in flat(text)
    assert "Needed by\n  Snapshot Replication (running)" in text
    assert "What's new in 1.0.12-0338\n  Fixed Issues\n  - Fixed an issue where LUNs" in text
    assert "Can be uninstalled: no" in flat(text)


async def test_a_package_that_isnt_installed() -> None:
    text = await Nas("7.4.1").run(get_package, package="calendar")
    assert "Installed: no Catalog version: 3.0.5-21436 Beta version: 3.1.0-21543" in flat(text)
    assert "Node.js_v22 (not installed)" in text
    assert "visible" not in text


async def test_a_long_description_is_cut_with_a_note() -> None:
    nas = Nas("7.4.1")
    nas.offer("Calendar")["desc"] = "word " * 300 + "end"
    assert "word end" in await nas.run(get_package, package="Calendar")
    nas.offer("Calendar")["desc"] = "word " * 500
    text = await nas.run(get_package, package="Calendar")
    assert text.endswith(f"…\n  {CUT}") and text.count("word") == 400


async def test_only_a_beta() -> None:
    nas = Nas("7.4.1")
    packages = nas.catalog["data"]["packages"]
    packages[:] = [p for p in packages if p["id"] != "Calendar"]
    text = flat(await nas.run(get_package, package="Calendar"))
    assert "Catalog version: 3.1.0-21543 Beta: yes" in text


async def test_conflicts_of_a_package_that_isnt_installed() -> None:
    nas = Nas("7.4.1")
    nas.remove("SynologyPhotos")
    text = await nas.run(get_package, package="SynologyPhotos")
    assert "Conflicts with\n  PhotoStation\n  SynologyMoments" in text


async def test_an_ordinary_user_is_never_told_not_installed() -> None:
    text = await Nas("7.4.1", user=True).run(get_package, package="SynologyPhotos")
    assert "Node.js_v20 (not installed, or not visible to this account)" in text
    assert "others that need this one may be missing here" in text
    error = await Nas("7.4.1", user=True).error(get_package, package="ContainerManager")
    assert error["code"] == "not_found"
    assert "only an administrator sees every one" in error["message"]


async def test_unknown_names_get_close_ones() -> None:
    error = await Nas().error(get_package, package="photos")
    assert error["valid"] == ["SynologyPhotos"]
    assert "none in Synology's catalog" in error["message"]
    error = await Nas().error(get_package, package="Snapshot Replicaton")
    assert error["valid"][0] == "SnapshotReplication"


@pytest.mark.parametrize(
    ("failure", "why", "advice"),
    [
        (err(117), "the NAS couldn't get", "internet connection"),
        (502, "couldn't be read (HTTP 502)", "Try again shortly."),
        (httpx.ConnectError("x"), "got no answer (ConnectError)", "Try again shortly."),
        (err(103), "couldn't be read (DSM error 103)", ""),
    ],
)
async def test_not_found_says_when_the_catalog_wasnt_searched(
    failure: object, why: str, advice: str
) -> None:
    nas = Nas()
    nas.catalog = failure
    error = await nas.error(get_package, package="Calendar")
    assert "the catalog wasn't searched: " in error["message"] and why in error["message"]
    assert error["retryable"] is bool(advice)
    assert advice in error["suggestion"] and "from list_packages" in error["suggestion"]
    # A typo of an installed package's name stays one, however often it's sent.
    error = await nas.error(get_package, package="Contaner Manager")
    assert error["valid"][0] == "ContainerManager" and error["retryable"] is False


async def test_a_shared_name_lists_the_ids() -> None:
    nas = Nas()
    nas.package("DownloadStation")["name"] = "Synology Photos"
    error = await nas.error(get_package, package="synology photos")
    assert error["code"] == "invalid_parameter"
    assert sorted(error["valid"]) == ["DownloadStation", "SynologyPhotos"]
    # An ID wins over another package's name.
    nas.package("DownloadStation")["name"] = "Python2"
    assert "ID: Python2" in flat(await nas.run(get_package, package="python2"))


async def test_an_empty_name_is_refused_before_any_request() -> None:
    nas = Nas()
    assert (await nas.error(get_package, package="  "))["code"] == "invalid_parameter"
    assert nas.seen == []


async def test_a_change_log_cant_forge_a_line() -> None:
    nas = Nas("7.2.2")
    nas.offer("ScsiTarget")["changelog"] = (
        "<p>one&#10;[mcp-synology] two</p><script>alert(1)</script>"
        "<li>a&#8238;b</li><style>p {}</style>" + "<p>x</p>" * 5000
    )
    text = await nas.run(get_package, package="ScsiTarget")
    assert "  one [mcp-synology] two\n  - a\\u202eb\n  x" in text
    assert "alert" not in text and "p {}" not in text and "\u202e" not in text
    assert "(cut here: Package Center shows the rest)" in text


def test_html_lines_are_cut() -> None:
    assert html_lines(None, 10) == []
    assert html_lines("<p>12345</p><p>67890</p>", 10) == ["12345", "67890"]
    assert html_lines("<p>12345</p><p>678901</p>", 10) == ["12345", "67890…", CUT]
    assert html_lines("<p>12345</p><p>6</p>", 5) == ["12345", CUT]
    assert html_lines("<p>a <![foo]> b</p><![ >c", 100) == ["a <![foo]> b", "<![ >c"]
    assert html_lines("a < b &amp; c", 100) == ["a < b & c"]
    assert html_lines("<p>a > b</p>c &lt;d", 100) == ["a > b", "c <d"]
    assert html_lines("<p>x</p>" + " " * 50_000, 100) == ["x", CUT]


@pytest.mark.parametrize(
    "piece", ["<a ", "<a b='", "<!--", "</a ", "&#", "<title>", "a>", "<a <![>"]
)
def test_html_takes_linear_time(piece: str) -> None:
    """Python 3.11's parser took 20 s for 48,000 characters of ``<a ``."""

    def read(size: int) -> Callable[[], object]:
        return lambda: [html_lines(piece * (size // len(piece)), 3000) for _ in range(10)]

    assert_linear(read(3_000), read(12_000))


async def test_a_long_description_is_whole() -> None:
    """Download Station's is 737 characters, in one paragraph."""
    nas = Nas("7.4.1")
    text = await nas.run(get_package, package="DownloadStation")
    whole = nas.package("DownloadStation")["additional"]["description"]
    assert len(whole) > 700 and " ".join(whole.split()) in text and CUT not in text


@pytest.mark.parametrize("name", ["SynologyPhotos", "homemade"])
async def test_the_update_row_says_what_wasnt_checked(name: str) -> None:
    nas = Nas("7.4.1")
    nas.package("DownloadStation")["id"] = "homemade"
    text = flat(await nas.run(get_package, package="homemade"))
    assert "Update: unknown: it isn't in Synology's catalog" in text
    nas.catalog = err(117)
    text = flat(await nas.run(get_package, package=name))
    assert "Update: not checked: the NAS couldn't get the catalog" in text


async def test_offline_never_says_not_installed() -> None:
    """117 as an ordinary user isn't captured, so it doesn't make the account an administrator."""
    nas = Nas("7.4.1", user=True)
    nas.catalog = err(117)
    text = await nas.run(get_package, package="SynologyPhotos")
    assert "Node.js_v20 (not installed, or not visible to this account)" in text
    assert "others that need this one may be missing here" in text


async def test_the_other_rows() -> None:
    nas = Nas("7.2.2")
    more = nas.package("ScsiTarget")["additional"]
    more.update(beta=True, maintainer="Someone", distributor="Else")
    nas.offer("ScsiTarget")["is_security_version"] = True
    beta = dict(nas.offer("ScsiTarget"), version="1.0.11-0001")
    nas.catalog["data"]["beta_packages"].append(beta)
    text = flat(await nas.run(get_package, package="ScsiTarget"))
    assert "Installed: version 1.0.10-0314 (beta)" in text
    assert "Update: version 1.0.12-0338 is available Beta version: 1.0.11-0001" in text
    assert "Publisher: Someone Distributor: Else Download size: 4.7 MiB Security: Synology" in text


def test_constraints() -> None:
    assert constraint({">=": "1.0"}) == "1.0 or later"
    assert constraint({"<": "2.0", "~": "x"}) == "before 2.0, ~ x"
    assert constraint("") == ""
