"""The images on the NAS, and the registry it gets them from."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

from mcp_synology.core.dsm_values import as_dict, dicts, dsm_str
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import (
    error_response,
    format_key_value,
    format_size,
    format_table,
    format_timestamp,
    synology_error_response,
)
from mcp_synology.core.paging import check_range
from mcp_synology.modules.containers.helpers import (
    HIDDEN,
    HUB,
    IMAGE,
    REGISTRY,
    ask,
    is_71,
    is_id,
    names_of,
    not_found,
    plain,
    program,
    raw_ask,
    read_containers,
    refuse_empty,
    split_host,
)

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

MAX_FOUND = 50
# DSM can't use the chosen registry, and gives no reason: ghcr.io without a login, and an http://
# address of one that wants https://.
NO_USE = 1053
NO_USE_ADVICE = (
    "Check its address, https:// or http:// included, and whether it needs a login, which the user "
    "can enter in Container Manager (Registry > Settings). pull_container_image may still download "
    "a public image by its full name, with the registry's host in front, as in "
    "ghcr.io/linuxserver/plex."
)
MAX_TAGS = 500
_SCHEME = re.compile(r"^https?://", re.IGNORECASE)
REMOTE_FAILED = 1052  # most failures at the registry: no such image, no connection, ...
UNTAGGED = "<none>"


async def read_images(client: DsmClient, operation: str) -> list[dict[str, Any]]:
    params = {"limit": "-1", "offset": "0", "show_dsm": "false"}
    reply = as_dict(await ask(client, operation, IMAGE, "list", params))
    return sorted(
        dicts(reply.get("images")), key=lambda i: str(i.get("repository") or "").casefold()
    )


def tags_of(image: dict[str, Any]) -> list[str]:
    tags = image.get("tags")
    return [str(t) for t in tags] if isinstance(tags, list) else []


def short_id(image: dict[str, Any]) -> str:
    return str(image.get("id") or "").removeprefix("sha256:")[:12]


def _created(image: dict[str, Any]) -> str:
    created = image.get("created")
    return format_timestamp(created)[:10] if isinstance(created, int) and created > 0 else "—"


def _size(image: dict[str, Any]) -> str:
    size = image.get("size")
    return format_size(size) if isinstance(size, int) else "—"


def users_of(image: dict[str, Any], containers: list[dict[str, Any]]) -> list[str]:
    """The containers made from ``image``: by its ID, or by name on DSM 7.1, which gives none."""
    names = {f"{image.get('repository')}:{t}" for t in tags_of(image)}
    return [
        str(c.get("name"))
        for c in containers
        if (c["ImageID"] == image.get("id") if c.get("ImageID") else c.get("image") in names)
    ]


async def list_container_images(client: DsmClient) -> str:
    operation = "List container images"
    images = await read_images(client, operation)
    if not images:
        return "There are no container images on this NAS."
    containers = await read_containers(client, operation)
    checked = not is_71(client)
    rows = []
    for image in images:
        row = [
            str(image.get("repository") or UNTAGGED),
            ", ".join(tags_of(image)) or "—",
            short_id(image),
            _size(image),
            _created(image),
            ", ".join(users_of(image, containers)) or "—",
        ]
        rows.append([*row, "yes" if image.get("upgradable") else "—"] if checked else row)
    headers = ["Repository", "Tags", "ID", "Size", "Built", "Used by"]
    if checked:
        headers.append("Update")
    count = len({i.get("id") for i in images})
    lines = [f"{count} image{'s' * (count != 1)}.", "", format_table(headers, rows)]
    if checked:
        lines += ["", "Update is what Container Manager shows: it may not have checked lately."]
    return "\n".join(lines)


def pick_image(
    operation: str, wanted: str, images: list[dict[str, Any]], otherwise: str = ""
) -> tuple[dict[str, Any], str]:
    """The image ``wanted`` names (``repository:tag``, a repository with one tag or a ``latest``
    one, or an ID), and its tag. ``otherwise``: what else to do when there's none."""
    for image in images:
        tags = tags_of(image)
        repository = image.get("repository")
        for tag in tags:
            if wanted == f"{repository}:{tag}":
                return image, tag
        if is_id(wanted, image.get("id")):
            return image, tags[0] if tags else UNTAGGED
    same = [(i, t) for i in images if i.get("repository") == wanted for t in tags_of(i)]
    for image, tag in same:
        if len(same) == 1 or tag == "latest":
            return image, tag
    known = [f"{i.get('repository')}:{t}" for i, t in same] or [
        f"{i.get('repository')}:{t}" for i in images for t in tags_of(i)
    ]
    not_found(operation, "image", "image", wanted, known, otherwise)


async def get_container_image(client: DsmClient, image: str) -> str:
    operation = "Get container image"
    wanted = refuse_empty(operation, "image", image)
    images = await read_images(client, operation)
    found, tag = pick_image(operation, wanted, images)
    repository = str(found.get("repository"))
    if is_71(client):
        if tag == UNTAGGED:
            error_response(
                ErrorCode.NOT_SUPPORTED,
                f"{operation} failed: DSM 7.1's Docker can't show an image that has no tag.",
                retryable=False,
                param="image",
                value=image,
                suggestion="list_container_images shows its size and date.",
            )
        params = {"image": dsm_str(repository), "tag": dsm_str(tag)}
    else:
        params = {"identity": dsm_str(str(found.get("id")))}
    more = as_dict(await ask(client, operation, IMAGE, "get", params))
    entry, command = more.get("entrypoint"), more.get("cmd")
    first = [*(entry if isinstance(entry, list) else []), *(command or [])][:1]
    ports = [f"{p.get('port')}/{p.get('protocol')}" for p in dicts(more.get("ports"))]
    volumes = more.get("volumes")
    users = users_of(found, await read_containers(client, operation))
    pairs = [
        ("Tags", ", ".join(tags_of(found)) or "—"),
        ("ID", short_id(found)),
        ("Size", _size(found)),
        ("Built", _created(found)),
        ("Used by", ", ".join(users) or "no container"),
        ("Program", program(first[0] if first else "")),
        ("Ports it uses", ", ".join(ports) or "none named"),
        ("Volumes it uses", ", ".join(map(str, volumes or [])) or "none named"),
        ("Variables", ", ".join(names_of(more.get("env"))) or "none"),
    ]
    return "\n".join(
        [
            format_key_value(pairs, repository),
            "",
            f"Variables are names only, and the program has no arguments. {HIDDEN}",
        ]
    )


# --- the registry ------------------------------------------------------------------

CHECK_ONLINE = (
    "Check the NAS's internet connection and DNS settings, and the registry chosen in Container "
    "Manager (Registry > Settings), then try again."
)


def _unreachable(operation: str) -> NoReturn:
    error_response(
        ErrorCode.UNAVAILABLE,
        f"{operation} failed: the NAS couldn't get an answer from the image registry.",
        retryable=True,
        suggestion=CHECK_ONLINE,
    )


async def _ask_registry(
    client: DsmClient,
    operation: str,
    method: str,
    params: dict[str, Any],
    failed: tuple[int, ...] = (REMOTE_FAILED,),
) -> Any:
    """A call DSM passes on to the registry; None when that failed there, by the codes `failed`."""
    try:
        return await raw_ask(client, operation, REGISTRY, method, params)
    except SynologyError as e:
        if e.code == NO_USE:
            error_response(
                ErrorCode.UNAVAILABLE,
                f"{operation} failed: DSM can't use the registry chosen in Container Manager.",
                retryable=False,
                suggestion="DSM gives no reason. list_image_registries shows which one is chosen. "
                f"{NO_USE_ADVICE}",
            )
        if e.code in failed:
            return None
        synology_error_response(operation, e)
    except httpx.ReadTimeout:
        # A firewall that drops the traffic: DSM itself gives up after 35 s.
        _unreachable(operation)


async def _search(client: DsmClient, operation: str, query: str, limit: int) -> dict[str, Any]:
    # `offset` changes nothing: DSM gives the first results again.
    size = str(limit)
    params = {"q": dsm_str(query), "offset": "0", "limit": size, "page_size": size}
    reply = await _ask_registry(client, operation, "search", params)
    if reply is None:
        _unreachable(operation)
    return as_dict(reply)


def _number(value: object) -> str:
    return f"{value:,}" if isinstance(value, int) else "—"


async def search_image_registry(client: DsmClient, query: str, limit: int = 20) -> str:
    operation = "Search image registry"
    check_range(operation, "limit", limit, 1, MAX_FOUND)
    wanted = refuse_empty(operation, "query", query)
    reply = await _search(client, operation, wanted, limit)
    found = dicts(reply.get("data"))[:limit]
    if not found:
        return (
            "The registry's search shows no image that matches. It can leave out one that's there."
        )
    rows = [
        [
            str(i.get("name")),
            "yes" if i.get("is_official") else "—",
            _number(i.get("star_count")),
            _number(i.get("downloads")),
            plain(i.get("description"), 120) or "—",
        ]
        for i in found
    ]
    table = format_table(["Image", "Official", "Stars", "Downloads", "Description"], rows)
    total = reply.get("total")
    head = f"The first {len(found)} of {_number(total)} images found at {found[0].get('registry')}."
    lines = [head, "", table]
    exact = wanted.removeprefix("library/").casefold()
    if " " not in exact and all(str(i.get("name")).casefold() != exact for i in found):
        cut = isinstance(total, int) and total > len(found)
        more = " A higher limit shows more of them." if cut and limit < MAX_FOUND else ""
        lines += [
            "",
            f"None of these is named exactly {exact!r}, but it may still be in the registry: the "
            f"search can miss an image that's there.{more}",
        ]
    return "\n".join(lines)


async def list_image_tags(
    client: DsmClient, image: str, contains: str | None = None, limit: int = 50
) -> str:
    operation = "List image tags"
    check_range(operation, "limit", limit, 1, MAX_TAGS)
    name = refuse_empty(operation, "image", _SCHEME.sub("", image.strip()))
    if ":" in name.rpartition("/")[2]:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: image is a name without a tag.",
            retryable=False,
            param="image",
            value=image,
            suggestion="Leave out the colon and what follows it; contains looks for a tag.",
        )
    host, there = split_host(name)
    if host.lower() == "hub.docker.com":  # its web pages: /r/linuxserver/plex, /_/nginx
        there = there.removeprefix("r/").removeprefix("_/")
    if host:
        refuse_empty(operation, "image", there)
    # DSM takes a registry's host for a part of the name, and fails: 1052, or 101 on 7.1 for a name
    # of three parts, and on all for a host with a port.
    failed = (REMOTE_FAILED, 101) if host else (REMOTE_FAILED,)
    reply = await _ask_registry(client, operation, "tags", {"repo": dsm_str(name)}, failed)
    if reply is None and host:
        error_response(
            ErrorCode.INVALID_PARAMETER,
            f"{operation} failed: image is a name without a registry's address ({host}). DSM looks "
            "in the registry chosen in Container Manager, which is Docker Hub unless it was "
            "changed.",
            retryable=False,
            param="image",
            value=image,
            suggestion=f"For Docker Hub (docker.io), the default registry, use {there}."
            if host.lower() in HUB
            else f"If {host} is the registry chosen there, use {there}. Otherwise DSM can't list "
            f"its tags: look for the image's page on {host}'s website.",
        )
    if reply is None:
        # DSM says the same of each cause. A search that fails too is taken for no way there,
        # but Docker Hub's often leaves out an image that's there: not showing it means nothing.
        same = {name, name.removeprefix("library/")}
        found = dicts((await _search(client, operation, name, MAX_FOUND)).get("data"))
        if any(i.get("name") in same for i in found):
            error_response(
                ErrorCode.UNAVAILABLE,
                f"{operation} failed: the registry has {name}, but DSM couldn't list its tags, and "
                "doesn't say why. It can't for an image with more than about 1,000.",
                retryable=False,
                param="image",
                value=image,
                suggestion="Look at the image's page on the registry's website for its tags. If "
                "it has fewer, try again in a few minutes.",
            )
        error_response(
            ErrorCode.UNAVAILABLE,
            f"{operation} failed: DSM couldn't list the tags of {name!r}, and doesn't say why. "
            "There may be no such image, or it has more than about 1,000 tags, which DSM can't "
            "list, or the registry failed just then. The registry's search doesn't show it, but "
            "that can leave out one that's there.",
            retryable=False,
            param="image",
            value=image,
            suggestion="Look for the image's page on its registry's website: it shows whether the "
            "name is right, and the tags. If it has fewer, try again in a few minutes. Don't take "
            "another image of a similar name instead.",
        )
    tags = [str(t.get("tag")) for t in dicts(reply)]
    match = [t for t in tags if (contains or "").casefold() in t.casefold()]
    if not match:
        what = f"None of {name}'s {len(tags)} tags holds {contains!r}." if tags else ""
        return what or f"The registry has no tags for {name}."
    some = f" that hold {contains!r}" if contains else ""
    count = f"{len(match)} tag{'s' * (len(match) != 1)}"
    first = f"; the first {limit}" if len(match) > limit else ""
    return f"{name} has {count}{some}{first}: {', '.join(match[:limit])}"
