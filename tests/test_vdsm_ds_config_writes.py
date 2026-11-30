"""Every vdsm test that writes Download Station's settings is marked to run last (#208).

A Download Station settings write stalls the next HTTP task created within seconds of it
(#208), so `tests/vdsm/conftest.py` runs the tests marked `ds_config_writes` after every
other test. This guard fails on a test that writes the settings without the marker, on
the test itself or its class: through the module's tools (`set_download_config`,
`set_schedule`) or a DSM call naming a settings-writing method.
"""

from __future__ import annotations

import ast
from pathlib import Path

VDSM = Path(__file__).parent / "vdsm"

# Tools that write Download Station's settings.
WRITER_TOOLS = {"set_download_config", "set_schedule"}
# DSM methods that do, when a test calls the API directly.
WRITER_METHODS = {"setserverconfig", "setconfig", "set"}
# The APIs those methods belong to (a bare "set" elsewhere isn't a DS settings write).
SETTINGS_APIS = ("SYNO.DownloadStation", "SYNO.DownloadStation2.Settings")


def _marked(decorators: list[ast.expr]) -> bool:
    return any("ds_config_writes" in ast.unparse(d) for d in decorators)


def _writes_settings(func: ast.AST) -> bool:
    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        name = callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", "")
        if name in WRITER_TOOLS:
            return True
        strings = [
            a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
        ]
        if any(s in WRITER_METHODS for s in strings) and (
            any(s.startswith(SETTINGS_APIS) for s in strings)
            or any(isinstance(a, ast.Name) and a.id == "scheduler" for a in node.args)
        ):
            return True
    return False


def _unmarked_writers(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for top in tree.body:
        classes = [top] if isinstance(top, ast.ClassDef) else []
        funcs = [top] if isinstance(top, ast.AsyncFunctionDef | ast.FunctionDef) else []
        for cls in classes:
            for item in cls.body:
                if isinstance(item, ast.AsyncFunctionDef | ast.FunctionDef):
                    marked = _marked(cls.decorator_list) or _marked(item.decorator_list)
                    if item.name.startswith("test") and not marked and _writes_settings(item):
                        found.append(f"{path.name}::{cls.name}::{item.name}")
        for func in funcs:
            if (
                func.name.startswith("test")
                and not _marked(func.decorator_list)
                and _writes_settings(func)
            ):
                found.append(f"{path.name}::{func.name}")
    return found


def test_every_ds_settings_writer_is_marked() -> None:
    unmarked = [name for path in sorted(VDSM.glob("test_*.py")) for name in _unmarked_writers(path)]
    assert not unmarked, (
        "These vdsm tests write Download Station's settings without "
        "@pytest.mark.ds_config_writes (#208): " + ", ".join(unmarked)
    )


def test_the_guard_sees_a_writer() -> None:
    """The scan finds what it's meant to: a tool call, and a direct DSM call."""
    source = """
class TestX:
    async def test_tool(self, c):
        await set_download_config(c, bt_max_download=1)

    async def test_direct(self, c):
        await c.request("SYNO.DownloadStation.Info", "setserverconfig", version=1)

    async def test_scheduler(self, c):
        scheduler = "SYNO.DownloadStation2.Settings.Scheduler"
        await c.request(scheduler, "set", version=1)

    async def test_read(self, c):
        await c.request("SYNO.DownloadStation.Info", "getconfig", version=1)
"""
    tree = ast.parse(source)
    cls = tree.body[0]
    assert isinstance(cls, ast.ClassDef)
    funcs = [f for f in cls.body if isinstance(f, ast.AsyncFunctionDef)]
    writers = [f.name for f in funcs if _writes_settings(f)]
    assert writers == ["test_tool", "test_direct", "test_scheduler"]
