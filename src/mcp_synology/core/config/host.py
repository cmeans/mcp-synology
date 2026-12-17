"""The rules for ``connection.host``: a bare host name or IP address."""

from __future__ import annotations

import ipaddress
import re

import httpx

from mcp_synology.core.errors import SETUP_COMMAND

# Characters a host name or IP address never has, beyond the ones `host_problems`
# explains on their own (`:`, `/`, `@`, brackets, whitespace).
_HOST_OTHER_BAD = frozenset("\\?#%\"'<>^`{|},;=&+$!*()~")


_BRACKETED = re.compile(r"\[([^\]]*)\](?::(.*))?")
_IPV6_ZONE = re.compile(r"[A-Za-z0-9._~-]+")
_IDNA_DOTS = str.maketrans({"。": ".", "．": ".", "｡": "."})
# Quoted in the config file: unquoted, `host: [fd00::1]` is a YAML list (pre-QA r2 on
# #511 PR 2). An env var or setup's prompt takes it as typed.
_IPV6_FILE_FORM = '"[fd00::1]", in quotes'
_INVALID_HOST = (
    "isn't a valid host name or IP address (an IPv4 address has four numbers from 0 to "
    "255 with no leading zeros; a name's parts are at most 63 characters)"
)
# Its own advice: such a host meets every rule _INVALID_HOST states (pre-QA on #532).
_BAD_PUNYCODE = (
    "starts with a part beginning xn--, which isn't valid punycode: write the name as it's "
    "spelled, or copy its xn-- form exactly"
)
# A last part that's a number (or 0x hex) makes the whole host an IPv4 address to URL
# parsers and the resolver, which expand a short one: `192.168.1` is 192.168.0.1, the
# router, not the NAS (WHATWG URL's "ends in a number" rule; pre-QA r3 on #511 PR 2).
_NUMERIC_LABEL = re.compile(r"(?:\d+|0[xX][0-9a-fA-F]*)", re.ASCII)
_SHORT_IPV4 = (
    "ends in a number, so it's read as an IPv4 address, but it isn't a whole one: write all "
    "four numbers (192.168.1.100), or a name whose last part isn't a number"
)


def host_problems(
    host: str,
    port_setting: str = "set connection.port",
    https_setting: str = "set https: true",
    ipv6_form: str = _IPV6_FILE_FORM,
    credentials_setting: str = f"go under auth or in the keyring ({SETUP_COMMAND})",
) -> list[str]:
    """What keeps ``host`` from being a bare host name or IP address, as advice (#511 PR 2).

    The URL is built as ``http(s)://{host}:{port}``, so a scheme, user name, port or path
    written into the host made a broken URL (a traceback, #504) or put a password into
    the server instructions, tool errors and logs (#476, #471). An IPv6 address goes in
    square brackets (`[fd00::1]`), as in a URL. Never quotes the host: it can hold a
    password. ``port_setting``, ``https_setting``, ``ipv6_form`` and
    ``credentials_setting`` say how to set the port, HTTPS, an IPv6 address and the
    credentials where the host came from (the file, an env var, setup's questions).
    """
    bracket_advice = (
        "has square brackets: square brackets hold only an IPv6 address, around all of "
        f"it, {ipv6_form}"
    )
    if not host.strip():
        return ["is empty"]
    problems = []
    rest = host
    if "://" in rest:
        problems.append(f"has a scheme: drop the http:// or https:// (for HTTPS, {https_setting})")
        rest = rest.split("://", 1)[1]
    if "@" in rest:
        problems.append(
            f"has a user name: user names and passwords {credentials_setting}, never in the host"
        )
        rest = rest.rsplit("@", 1)[1]
    if "/" in rest:
        problems.append("has a path: the host takes no path")
        rest = rest.split("/", 1)[0]
    port = f"has a port: {port_setting} instead"
    if bracketed := _BRACKETED.fullmatch(rest):
        # `[fd00::1]` is the right form, also inside a URL (`https://[fd00::1]:5001`):
        # only what surrounds it is wrong.
        try:
            ipaddress.IPv6Address(bracketed[1])
        except ValueError:
            problems.append(bracket_advice)
        else:
            # ipaddress takes any zone text (`fe80::1%a\b`); a URL's zone is RFC 6874's
            # unreserved characters (QA round 1 on #532).
            zone = bracketed[1].partition("%")[2]
            if "%" in bracketed[1] and not _IPV6_ZONE.fullmatch(zone):
                problems.append(
                    "has an IPv6 zone (after %) with characters other than letters, digits, "
                    "'.', '_', '~' and '-'"
                )
        if bracketed[2] is not None:
            problems.append(port)
    else:
        try:
            ipaddress.IPv6Address(rest)
        except ValueError:
            pass
        else:
            return [*problems, f"is an IPv6 address: write it in square brackets, {ipv6_form}"]
        if "[" in rest or "]" in rest:
            # A half-bracketed IPv6 address has colons too: they aren't a port then.
            problems.append(bracket_advice)
        elif ":" in rest:
            problems.append(port)
    if any(c.isspace() or not c.isprintable() for c in host):
        problems.append("has a space or an invisible character")
    if not bracketed and any(c in _HOST_OTHER_BAD for c in rest):
        problems.append("has a character a host name can't have")
    if not problems and (rest.startswith(".") or ".." in rest):
        problems.append("has an empty part (a leading dot, or two dots in a row)")
    if problems:
        return problems
    # What's left is a name or address that looks bare; the URL library has the final
    # say (`999.1.1.1`, `01.2.3.4`, a name IDNA can't encode), or the URL built from it
    # fails with a traceback (pre-QA r2 on #511 PR 2).
    normalized = _url_host(host)
    if normalized is None:
        # Only if that part is what fails: the advice blamed a valid first part for a bad
        # later one (`xn--bcher-kva.my_nas`, #543).
        first = host.translate(_IDNA_DOTS).split(".", 1)[0]
        if first.lower().startswith("xn--") and _url_host(first) is None:
            return [_BAD_PUNYCODE]
        return [_INVALID_HOST]
    if bracketed:
        return []
    # As _INVALID_HOST says, which httpx doesn't check (QA round 1 on #532). On the host as
    # sent: `.host` decodes a first `xn--` part, so it would measure the short form (QA
    # round 2).
    sent = httpx.URL(f"http://{host}/").raw_host.decode("ascii")
    if any(len(label) > 63 for label in sent.split(".")):
        return [_INVALID_HOST]
    # The numeric rule reads the host as httpx will use it: IDNA maps `。`, `．` and `｡`
    # to `.`, so `192。168。1` is `192.168.1` (pre-QA r4), as WHATWG checks "ends in a
    # number" after domain-to-ASCII.
    bare = normalized.removesuffix(".")
    if _NUMERIC_LABEL.fullmatch(bare.rsplit(".", 1)[-1]):
        try:
            ipaddress.IPv4Address(bare)
        except ValueError:
            return [_SHORT_IPV4]
        if bare != normalized:
            # `192.168.1.100.` resolves nowhere, and gave the instance ID `192`, shared by
            # every such host (pre-QA r4). A name's trailing dot (`nas.local.`) is fine.
            return ["has a dot after the IPv4 address: drop it"]
    return []


def _url_host(host: str) -> str | None:
    """``host`` as httpx reads it, or None if it refuses it: a name IDNA-mapped and lower-case,
    an IPv6 address as written. A name whose first part is `xn--` comes back decoded (`.host`
    does that); `raw_host` is what's sent.

    Both steps can fail: building the URL (`httpx.InvalidURL`), and reading `.host`,
    which decodes an `xn--` first label and raises idna's own error (a UnicodeError)
    for a malformed one, its text decoded from the host (QA round 1 on #532).
    """
    try:
        return httpx.URL(f"http://{host}/").host
    except (httpx.InvalidURL, UnicodeError):
        return None


def host_message(problems: list[str], *, hidden_note: bool = True) -> str:
    """The advice for a host `host_problems` refused, without the host.

    ``hidden_note=False`` leaves out why the host isn't shown, for setup's prompt, where
    it's right above (pre-QA on #532).
    """
    if problems == ["is empty"]:
        return "must be a bare host name or IP address, and it is empty."
    return (
        "must be a bare host name or IP address, and it "
        + "; it ".join(problems)
        + (". It isn't shown, since it may hold a password." if hidden_note else ".")
    )
