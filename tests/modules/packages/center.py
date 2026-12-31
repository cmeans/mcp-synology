"""A Package Center that changes: the captured lists, and the write calls as DSM answered them on
all four vdsm versions (2026-12-30; docs/specs/packages-module-spec.md, "Phase 2 tools")."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx

from mcp_synology.core import deadline
from mcp_synology.core.state import ApiInfoEntry
from tests.modules.packages.dsm import PACKAGE, SERVER, Nas, err
from tests.virtual_clock import VirtualClock

if TYPE_CHECKING:
    import pytest

INSTALLATION = "SYNO.Core.Package.Installation"
CONTROL = "SYNO.Core.Package.Control"
UNINSTALLATION = "SYNO.Core.Package.Uninstallation"
VOLUME = {"mount_point": "/volume1", "size_free": "15289761792"}


def refused(code: int, **details: Any) -> dict[str, Any]:
    """A refusal as captured: DSM names the packages in one string."""
    reply = err(code)
    reply["error"]["errors"] = {"message": "", "worker_message": [], **details}
    return reply


def ok(data: Any = None) -> dict[str, Any]:
    return {"success": True, "data": data if data is not None else {}}


class Center(Nas):
    """``steps`` is how many `status` calls a task takes to end; ``fails`` are packages whose
    install ends without them being installed, and without DSM saying so."""

    def __init__(self, version: str = "7.4.1", *, user: bool = False) -> None:
        super().__init__(version, user=user)
        for api in (INSTALLATION, CONTROL, UNINSTALLATION):
            self.apis[api] = ApiInfoEntry(
                path="entry.cgi", min_version=1, max_version=3, request_format="JSON"
            )
        self.user = user
        for p in self.installed["data"]["packages"]:
            p["additional"]["status"] = "running"  # settled after the boot
        for i, o in enumerate(self.catalog["data"].get("packages", []) if not user else []):
            # The fixtures leave these out.
            o.setdefault("link", f"https://global.synologydownload.com/{o['id']}.spk")
            o.setdefault("md5", f"{i:032}")
        self.steps = 3
        self.fails: set[str] = set()
        self.tasks: dict[str, int] = {}
        self.plan: dict[str, Any] = {}
        self.volumes: list[dict[str, str]] = [VOLUME]
        self.replies: dict[str, Any] = {}  # "stop": what to answer in place of the real thing
        self.ignores: set[str] = set()  # methods that answer success and change nothing

    def add(self, package: str, version: str = "1.0-1", **more: Any) -> dict[str, Any]:
        entry = {
            "id": package,
            "name": more.pop("name", package),
            "version": version,
            "additional": {"status": "running", "startable": True, "ctl_uninstall": True, **more},
        }
        self.installed["data"]["packages"].append(entry)
        return entry

    def sell(self, package: str, version: str = "2.0-1", **more: Any) -> dict[str, Any]:
        offer = {
            "id": package,
            "dname": more.pop("dname", package),
            "version": version,
            "link": f"https://global.synologydownload.com/{package}.spk",
            "md5": "12345678901234567890123456789012",
            "size": 2074810,
            "type": 0,
            "qinst": True,
            "qupgrade": True,
            **more,
        }
        self.catalog["data"]["packages"].append(offer)
        return offer

    def has(self, package: str) -> bool:
        return any(p["id"] == package for p in self.installed["data"]["packages"])

    def sent(self, method: str) -> list[dict[str, str]]:
        return [q for q in self.seen if q["method"] == method]

    def _handler(self, request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        if query["api"] in (PACKAGE, SERVER):
            return super()._handler(request)
        self.seen.append(query)
        method = query["method"]
        version = "2" if method == "check" else "1"
        assert query["version"] == version
        reply = self.replies.get(method)
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            reply = err(105) if self.user else getattr(self, f"_{method}")(query)
        return httpx.Response(200, json=reply)

    # --- start, stop, uninstall ---

    def _needing(self, package: str) -> list[str]:
        return [
            p["name"]
            for p in self.installed["data"]["packages"]
            if package in (p["additional"].get("dependent_packages") or {})
            and p["additional"]["status"] != "stop"
        ]

    def _control(self, query: dict[str, str], status: str, code: int) -> dict[str, Any]:
        package = json.loads(query["id"])
        if code == 4582 and self._needing(package):
            return refused(code, packages=", ".join(self._needing(package)))
        if self.has(package) and query["method"] not in self.ignores:
            self.package(package)["additional"]["status"] = status
        return ok({"message": "", "worker_message": []})  # for an unknown package too

    def _stop(self, query: dict[str, str]) -> dict[str, Any]:
        return self._control(query, "stop", 4582)

    def _start(self, query: dict[str, str]) -> dict[str, Any]:
        needs = self.package(json.loads(query["id"]))["additional"].get("dependent_packages") or {}
        off = [p for n in needs if (p := self.package(n))["additional"]["status"] == "stop"]
        if off:
            return refused(4584, unstart_packages=off[0]["name"], uninstall_packages={})
        return self._control(query, "running", 0)

    def _uninstall(self, query: dict[str, str]) -> dict[str, Any]:
        package = json.loads(query["id"])
        assert json.loads(query["extra_values"]) == "{}"  # an object gets 120
        if self._needing(package):
            return refused(4562, packages=", ".join(self._needing(package)))
        if "uninstall" not in self.ignores:
            self.remove(package)
        return ok({"message": "", "worker_message": []})

    # --- install, upgrade ---

    def _get_queue(self, query: dict[str, str]) -> dict[str, Any]:
        (wanted,) = json.loads(query["pkgs"])
        empty: dict[str, Any] = {
            f"{k}_pkgs": []
            for k in ("broken", "cause_pausing", "conflicted", "non_exist", "paused", "replaced")
        }
        needs = self.offer(wanted["pkg"]).get("deppkgs") or {}
        ids = [n for n in needs if not self.has(n)] + [wanted["pkg"]]
        queue = [{"pkg": i, "beta": False, "volume": ""} for i in ids]
        return ok({**empty, "queue": queue, **self.plan})

    def _check(self, query: dict[str, str]) -> dict[str, Any]:
        assert query["blCheckDep"] == "false"
        data: dict[str, Any] = {"volume_count": len(self.volumes), "volume_list": self.volumes}
        if self.has(json.loads(query["id"])):
            data["volume_path"] = "/volume1"
        return ok(data)

    def _install(self, query: dict[str, str]) -> dict[str, Any]:
        # DSM reads an unquoted checksum as a number, and refuses a quoted size.
        assert isinstance(json.loads(query["checksum"]), str)
        package = json.loads(query["name"])
        offer = self.offer(package)
        assert json.loads(query["url"]) == offer["link"]
        assert query["filesize"] == str(offer["size"])
        assert (query["type"], query["blqinst"]) == ("0", "true")
        assert json.loads(query["operation"]) == query["method"]
        self.tasks[package] = self.steps
        return ok({"progress": 1e-05, "taskid": f"@SYNOPKG_DOWNLOAD_{package}"})

    def _upgrade(self, query: dict[str, str]) -> dict[str, Any]:
        return self._install(query) if self.has(json.loads(query["name"])) else err(4545)

    def _status(self, query: dict[str, str]) -> dict[str, Any]:
        package = json.loads(query["task_id"]).removeprefix("@SYNOPKG_DOWNLOAD_")
        left = self.tasks.get(package)
        if left is None:
            return ok({"finished": True})  # what a failed or unknown task gets too
        if left > 1:
            self.tasks[package] = left - 1
            return ok({"finished": False, "installing": False, "progress": 0.43})
        if left == 1:
            self.tasks[package] = 0
            return ok({"finished": True, "installing": True, "success": True})
        del self.tasks[package]
        if package not in self.fails:
            self._arrive(package)
        return ok({"finished": True})

    def _arrive(self, package: str) -> None:
        offer = self.offer(package)
        if not self.has(package):
            self.add(package, name=offer["dname"], dependent_packages=offer.get("deppkgs"))
        self.package(package)["version"] = offer["version"]
        last = [q for q in self.seen if q["method"] in ("install", "upgrade")][-1]
        state = "running" if json.loads(last["installrunpackage"]) else "stop"
        self.package(package)["additional"]["status"] = state


def unread_after(nas: Center, method: str, failure: Any, package: str = "") -> None:
    """Every read of the installed list fails once ``method`` was sent (for ``package``)."""
    real = nas._handler

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params
        sent = [q for q in nas.sent(method) if package in q.get("name", "")]
        if query["api"] == PACKAGE and sent:
            if isinstance(failure, Exception):
                raise failure
            if isinstance(failure, httpx.Response):
                return failure
            return httpx.Response(200, json=failure)
        return real(request)

    nas._handler = handler  # type: ignore[method-assign]


def on_the_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulated time for the running test: a call's 45 s take none."""
    VirtualClock(monkeypatch).patch_module(deadline)
