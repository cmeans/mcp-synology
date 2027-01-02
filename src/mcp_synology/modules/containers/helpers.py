"""What the container tools share: the calls, a missing or stopped package, and finding a
container by its name (docs/specs/containers-module-spec.md)."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, NoReturn

from mcp_synology.core.dsm_values import as_dict, dicts
from mcp_synology.core.errors import ErrorCode, SynologyError
from mcp_synology.core.formatting import cut_escaped, error_response, synology_error_response
from mcp_synology.core.packages import package_problem

if TYPE_CHECKING:
    from mcp_synology.core.client import DsmClient

CONTAINER = "SYNO.Docker.Container"
RESOURCE = "SYNO.Docker.Container.Resource"
CONTAINER_LOG = "SYNO.Docker.Container.Log"
EVENT_LOG = "SYNO.Docker.Log"
IMAGE = "SYNO.Docker.Image"
NETWORK = "SYNO.Docker.Network"
PROJECT = "SYNO.Docker.Project"
REGISTRY = "SYNO.Docker.Registry"
_PACKAGES = "SYNO.Core.Package"

# DSM 7.1 has the Docker package, 7.2 and later Container Manager (all four vdsm versions).
_DOCKER = ("Docker", "Docker")
_CONTAINER_MANAGER = ("ContainerManager", "Container Manager")

# Docker's color and cursor codes, as core writes the escape character of a reply (#604).
_TERMINAL_CODES = re.compile(r"\\x1b\[[0-?]*[ -/]*[@-~]")

_QUOTED_PROGRAM = re.compile(r'exec: "(?:\\.|[^"\\])*"')
# Spaces, and the start of what core writes for a character it escapes, such as a line break (#604).
_BETWEEN_WORDS = re.compile(r"\s|\\[nrxuU]")

# The system's reason at the end of a line of a log, whose line breaks core writes as `\\n`.
_REASON = re.compile(r": [^:=,\\]*(?=\\n|$)")

HIDDEN = "Values can hold passwords, so they aren't shown: Container Manager shows them."


def is_71(client: DsmClient) -> bool:
    """DSM 7.1's Docker package, whose calls differ: it's the one without projects."""
    return PROJECT not in client.apis


async def refuse_package(client: DsmClient, operation: str) -> NoReturn:
    """The calls aren't there, or answer 102: say what the package's state is."""
    try:
        reply = await client.request(
            _PACKAGES, "list", version=2, params={"additional": json.dumps(["status"])}
        )
    except SynologyError as e:
        synology_error_response(operation, e)
    ids = {p.get("id") for p in dicts(as_dict(reply).get("packages"))}
    needed = _DOCKER if _DOCKER[0] in ids else _CONTAINER_MANAGER
    if needed[0] not in ids:
        error_response(
            ErrorCode.API_NOT_FOUND,
            f"{operation} failed: Container Manager (Docker on DSM 7.1) isn't installed on this "
            "NAS, or this account isn't a DSM administrator and can't see it.",
            retryable=False,
            suggestion=(
                "Ask the user to install it in Package Center, or to use an administrator "
                "account, then to restart mcp-synology: it reads the NAS's list of APIs when it "
                "starts."
            ),
        )
    if problem := package_problem(reply, [needed]):
        error_response(
            ErrorCode.UNAVAILABLE,
            f"{operation} failed: {problem.text} on this NAS.",
            retryable=problem.retryable,
            # DSM's status stays `stop` for the first seconds of a start.
            suggestion=problem.suggestion
            if problem.retryable
            else f"If it was just started, try again shortly. {problem.suggestion}",
        )
    error_response(
        ErrorCode.UNAVAILABLE,
        f"{operation} failed: {needed[1]} is running, but didn't offer what this needs.",
        retryable=False,
        suggestion=(
            "If it was just installed, updated or started, ask the user to restart mcp-synology: "
            "it reads the NAS's list of APIs when it starts."
        ),
    )


async def raw_ask(
    client: DsmClient,
    operation: str,
    api: str,
    method: str,
    params: dict[str, Any] | None = None,
    read_timeout: float | None = None,
    post_form: bool = False,
) -> Any:
    """One call. DSM's own errors are raised, but for the package's state and the account's.
    ``post_form``: for parameters that can hold a password, which a URL would put in logs."""
    if api not in client.apis:
        await refuse_package(client, operation)
    try:
        return await client.request(
            api,
            method,
            version=1,
            params=params or {},
            read_timeout=read_timeout,
            post_form=post_form,
        )
    except SynologyError as e:
        if e.code == 102:
            await refuse_package(client, operation)
        # Only a list: `Image get` has the same code for an image it doesn't know.
        if e.code == 1202 and method == "list":
            error_response(
                ErrorCode.UNAVAILABLE,
                f"{operation} failed: Docker isn't answering on this NAS; it may be starting.",
                retryable=True,
                suggestion=(
                    "Try again shortly. If it goes on, ask the user to check Container Manager "
                    "(Docker on DSM 7.1) in Package Center."
                ),
            )
        if e.code == 105:
            error_response(
                ErrorCode.PERMISSION_DENIED,
                f"{operation} failed: DSM lets only administrators see containers.",
                retryable=False,
                suggestion="Configure this connection with a DSM administrator account.",
            )
        raise


async def ask(
    client: DsmClient,
    operation: str,
    api: str,
    method: str,
    params: dict[str, Any] | None = None,
) -> Any:
    """``raw_ask``, any failure being the tool's."""
    try:
        return await raw_ask(client, operation, api, method, params)
    except SynologyError as e:
        synology_error_response(operation, e)


async def read_containers(client: DsmClient, operation: str) -> list[dict[str, Any]]:
    """Every container, by name."""
    # `type` "running" and "stopped" go by DSM's own state, which calls a paused one stopped.
    params = {"limit": "-1", "offset": "0", "type": json.dumps("all")}
    reply = as_dict(await ask(client, operation, CONTAINER, "list", params))
    return sorted(dicts(reply.get("containers")), key=lambda c: str(c.get("name")).casefold())


def not_found(
    operation: str, what: str, param: str, value: str, names: list[str], otherwise: str = ""
) -> NoReturn:
    many = f"{what[:-1]}ies" if what.endswith("y") else f"{what}s"
    error_response(
        ErrorCode.NOT_FOUND,
        f"{operation} failed: no {what} is named {value!r}.",
        retryable=False,
        param=param,
        value=value,
        valid=names[:50],
        suggestion=(f"Use one of the valid {many}." if names else f"The NAS has no {many}.")
        + otherwise,
    )


def refuse_empty(operation: str, param: str, value: str) -> str:
    """``value`` without the spaces around it, or a refusal when that leaves nothing."""
    if text := value.strip():
        return text
    error_response(
        ErrorCode.INVALID_PARAMETER,
        f"{operation} failed: {param} is empty.",
        retryable=False,
        param=param,
        value=value,
        suggestion=f"Give {param} a value.",
    )


def is_id(wanted: str, full: object) -> bool:
    """Whether ``wanted`` is a Docker ID or the start of one, at least the 12 characters
    Docker shows."""
    text = str(full or "").removeprefix("sha256:")
    start = wanted.removeprefix("sha256:").lower()
    return len(start) >= 12 and text.startswith(start)


def pick(
    operation: str, what: str, param: str, value: str, found: list[dict[str, Any]]
) -> dict[str, Any]:
    """The one of ``found`` that ``value`` names: its exact name, its ID, or its name in another
    case when only one has it."""
    wanted = refuse_empty(operation, param, value)
    exact = [f for f in found if f.get("name") == wanted or is_id(wanted, f.get("id"))]
    loose = [f for f in found if str(f.get("name")).casefold() == wanted.casefold()]
    if exact or len(loose) == 1:
        return (exact or loose)[0]
    not_found(operation, what, param, value, [str(f.get("name")) for f in found])


def state_word(details: dict[str, Any]) -> str:
    """Docker's own word for the state, to decide by; ``docker_state`` is what to show."""
    state = as_dict(details.get("State"))
    return str(state.get("Status") or details.get("status") or "unknown")


def docker_state(details: dict[str, Any]) -> str:
    """Docker's own state, with the exit code: DSM's ``status`` calls a paused one stopped."""
    state = as_dict(details.get("State"))
    text = state_word(details)
    code = state.get("ExitCode")
    if text == "exited":
        return f"exited (code {code})"
    if text == "restarting":
        return f"restarting (last exit code {code})"
    health = as_dict(state.get("Health")).get("Status")
    return f"{text}, {health}" if health and health != "none" else text


def is_running(container: dict[str, Any]) -> bool:
    return state_word(container) == "running"


def plain(text: object, limit: int) -> str:
    """A program's output without terminal codes and the line break at its end, cut at
    ``limit`` characters."""
    line = _TERMINAL_CODES.sub("", str(text or ""))
    while line.endswith(("\\n", "\\r")):
        line = line[:-2]
    short = cut_escaped(line, limit)
    return short if short == line else f"{short}… (cut)"


def _words(command: object) -> list[str]:
    return [w for w in _BETWEEN_WORDS.split(str(command or "")) if w]


# A variable written before the program, as a shell takes it. Docker takes it for the program.
_VARIABLE = re.compile(r"[A-Za-z_]\w*=")


def program(command: object) -> str:
    """A command line's program: its arguments can hold passwords in forms no pattern finds."""
    words = _words(command)
    if words and _VARIABLE.match(words[0]):
        return "(hidden)"
    return words[0] if words else "—"


def without_mount_options(text: object) -> str:
    """Docker's error without the options of a mount that failed, which hold the password of a
    share on another NAS. Docker masks ``password=`` from version 23 on, but not ``pass=``."""
    whole = str(text or "")
    head, found, rest = whole.partition(", data: ")
    if not found or "mount " not in head:
        return whole
    reason = rest.rpartition(": ")[2]  # the system's, unless it was cut off
    return f"{head}{found}(hidden)" + (f": {reason}" if not re.search("[=,]", reason) else "")


def log_without_mount_options(log: str) -> str:
    """The same for a log of many lines, before it's split: the options can hold a ``\\n`` too."""
    first, *rest = parts = log.split(", data: ")
    shown = [first]
    for before, part in zip(parts, rest, strict=False):
        if "mount " in before.rpartition("\\n")[2]:
            reason = _REASON.search(part)
            part = "(hidden)" + (part[reason.start() :] if reason else "")
        shown.append(part)
    return ", data: ".join(shown)


# Compose's errors that end in a value of the compose file or of `.env`, which can be a password and
# run over several lines. Only after the error's own start, so a program's output can't set it off.
_QUOTED_VALUE = re.compile(
    r"((?:^|\\n)(?:parsing|failed to read) /.*?(?:with another \$\.|unterminated quoted value|"
    r"Invalid template:|unknown anchor|in variable name)).*",
    re.DOTALL,
)


def log_without_values(log: str) -> str:
    """A build's log without the value a broken one is quoted in."""
    return _QUOTED_VALUE.sub(r"\1 (value hidden)", log)


# A program that couldn't be started: quoted with Docker's escapes, then plain in `stat <path>`, up
# to the system's reason. Without a reason that can be told apart, all that follows is hidden.
_PROGRAM_IN_LOG = re.compile(r'exec: "((?:\\.|[^"\\])*)"(: stat (?:.*?(?=: [a-z ]+: unknown)|.*))?')


def _without_arguments(found: re.Match[str]) -> str:
    words = [w for w in re.split(r"\s|\\[nrt]", found[1]) if w]
    if len(words) < 2 and not (words and _VARIABLE.match(words[0])):
        return found[0]  # nothing to hide, as in `docker_error`
    name = program(words[0])
    return f'exec: "{name}"' + (f": stat {name}" if found[2] else "")


def log_without_arguments(log: str) -> str:
    """A build's log without the arguments of a program that couldn't be started, which Docker
    quotes with it when both were given as one string (``docker_error``, for a container)."""
    return _PROGRAM_IN_LOG.sub(_without_arguments, log)


def docker_error(details: dict[str, Any], error: str = "") -> str:
    """Why Docker couldn't start it, or ``error``, what it said of another call. Docker quotes
    the program it ran, which is the whole command when that was given as one string, arguments
    and passwords with it."""
    text = without_mount_options(error or as_dict(details.get("State")).get("Error"))
    path = str(details.get("Path") or "")
    words = _words(path)
    if len(words) < 2 and not (
        words and _VARIABLE.match(words[0])
    ):  # nothing to hide, and a stray space or `\r` in it may be the cause
        return text
    name = program(path)
    # Quoted, with Docker's own escapes, and then plain for a path (`stat <path>: no such file`).
    return _QUOTED_PROGRAM.sub(lambda _: f'exec: "{name}"', text).replace(path, name)


def why(e: Exception) -> str:
    """A failed read's reason for a note: httpx gives a timeout no text."""
    return str(e) or type(e).__name__


def names_of(env: object) -> list[str]:
    """The names of ``NAME=value`` settings, or of DSM's ``{"key", "value"}`` ones."""
    if not isinstance(env, list):
        return []
    return [
        str(e.get("key")) if isinstance(e, dict) else str(e).partition("=")[0] for e in env if e
    ]


# Docker Hub's names; `registry.hub.docker.com` is what Container Manager calls it.
HUB = (
    "docker.io",
    "registry.hub.docker.com",
    "hub.docker.com",
    "index.docker.io",
    "registry-1.docker.io",
)


def split_host(name: str) -> tuple[str, str]:
    """The registry's host an image's name starts with, by Docker's rule, or an empty string, and
    the rest of the name."""
    host, slash, rest = name.partition("/")
    if slash and ("." in host or ":" in host or host == "localhost"):
        return host, rest
    return "", name
