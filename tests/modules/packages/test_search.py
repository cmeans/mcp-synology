"""search_packages against the vdsm captures."""

from __future__ import annotations

import pytest

from mcp_synology.modules.packages.search import search_packages
from tests.modules.packages.dsm import PACKAGE, VERSIONS, Nas, err


@pytest.mark.parametrize("version", VERSIONS)
async def test_every_version(version: str) -> None:
    nas = Nas(version)
    text = await nas.run(search_packages)
    assert text.startswith(
        f"{len(nas.catalog['data']['packages'])} packages in Synology's catalog."
    )
    installed = nas.package("SynologyPhotos")["version"]
    line = next(x for x in text.splitlines() if "SynologyPhotos" in x)
    assert line.count(installed) == 2  # offered, and installed


async def test_names_come_before_descriptions() -> None:
    nas = Nas()
    nas.offer("AntiVirus")["desc"] = "Keeps photo folders clean"
    lines = (await nas.run(search_packages, query="PHOTO")).splitlines()
    assert lines[0] == "2 of the 16 packages in Synology's catalog match."
    assert ["SynologyPhotos" in lines[4], "AntiVirus" in lines[5]] == [True, True]


async def test_every_word_must_match() -> None:
    assert "No package" in await Nas().run(search_packages, query="photos antivirus")
    assert "HyperBackup" in await Nas().run(search_packages, query="backup hyper")


@pytest.mark.parametrize("category", ["backup", "Backup", " BACKUP "])
async def test_a_category(category: str) -> None:
    text = await Nas().run(search_packages, category=category)
    assert "HyperBackup" in text and "SynologyPhotos" not in text


async def test_an_unknown_category_lists_the_real_ones() -> None:
    error = await Nas().error(search_packages, category="games")
    assert "Multimedia" in error["valid"] and len(error["valid"]) == 8


async def test_betas_only_when_asked() -> None:
    text = await Nas().run(search_packages, query="calendar")
    assert "Beta" not in text.splitlines()[2]
    assert "3 beta packages weren't searched (include_beta)." in text
    text = await Nas().run(search_packages, query="calendar", include_beta=True)
    betas = [x.split()[-1] for x in text.splitlines() if x.startswith("  Synology Calendar ")]
    assert betas == ["—", "yes"]
    assert "weren't searched" not in text


async def test_pages() -> None:
    first = await Nas().run(search_packages, limit=10)
    assert "Showing 1–10 of 16; offset=10 shows more." in first
    last = await Nas().run(search_packages, limit=10, offset=10)
    assert "Showing 11–16 of 16." in last
    assert "offset 99 is past the last one" in await Nas().run(search_packages, offset=99)


@pytest.mark.parametrize("bad", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
async def test_ranges(bad: dict[str, int]) -> None:
    nas = Nas()
    assert (await nas.error(search_packages, **bad))["code"] == "invalid_parameter"
    assert nas.seen == []


async def test_an_ordinary_user_is_refused() -> None:
    nas = Nas("7.1", user=True)
    error = await nas.error(search_packages)
    assert error["code"] == "permission_denied"
    assert "administrator" in error["suggestion"]
    assert PACKAGE not in {q["api"] for q in nas.seen}


async def test_offline() -> None:
    nas = Nas()
    nas.catalog = err(117)
    assert (await nas.error(search_packages))["code"] == "unavailable"


async def test_the_columns_and_the_order() -> None:
    lines = (await Nas("7.4.1").run(search_packages, category="multimedia")).splitlines()
    names = [x.strip().split("  ")[0] for x in lines[4:] if x.startswith("  ")]
    assert len(names) > 1 and names == sorted(names, key=str.casefold)
    row = next(x for x in lines if "SynologyPhotos" in x)
    assert "Synology Inc." in row and "149.8 MiB" in row


async def test_a_compilation_isnt_a_category() -> None:
    nas = Nas()
    nas.catalog["data"]["categories"][0]["isCompilation"] = True
    error = await nas.error(search_packages, category="backup")
    assert "Backup" not in error["valid"]
