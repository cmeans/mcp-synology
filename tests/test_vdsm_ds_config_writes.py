"""Every vdsm test that writes Download Station's settings is marked to run last (#208).

A Download Station settings write can stall the next HTTP task created within seconds of it
(#208), so `tests/vdsm/conftest.py` runs the tests marked `ds_config_writes` after every
other test. This guard fails on a test that writes the settings without the marker (on the
test, its class or the module's `pytestmark`), and on any fixture that writes them, since a
fixture's write lands before whichever test uses it. A write is a call to the module's tools
(`set_download_config`, `set_schedule`), or a DSM call naming `setserverconfig`,
`setconfig`, or the DS2 scheduler's `set`, as a literal, a local or module-level string
name, or a keyword. A write hidden in a helper the test calls isn't seen.
"""

from __future__ import annotations

import ast
from pathlib import Path

VDSM = Path(__file__).parent / "vdsm"

# Tools that write Download Station's settings.
WRITER_TOOLS = {"set_download_config", "set_schedule"}
# DSM methods that only write settings, whatever the API is named.
WRITER_METHODS = {"setserverconfig", "setconfig"}
# The DS2 scheduler's "set" (a bare "set" elsewhere isn't a settings write).
SCHEDULER = "SYNO.DownloadStation2.Settings.Scheduler"


def _is_mark(node: ast.expr) -> bool:
    """Exactly `pytest.mark.ds_config_writes` (not a `pytest.param(marks=...)` inside a
    parametrize, which marks one case only, #208 pre-QA r3)."""
    return ast.unparse(node) == "pytest.mark.ds_config_writes"


def _marked(decorators: list[ast.expr]) -> bool:
    return any(_is_mark(d) for d in decorators)


def _module_marked(tree: ast.Module) -> bool:
    """`pytestmark = pytest.mark.ds_config_writes` (or a list holding it); the last
    assignment counts, as in pytest (#208 fragment review)."""
    for node in reversed(tree.body):
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AnnAssign) and node.value is not None
            else []
        )
        if any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets):
            value = node.value  # type: ignore[union-attr]
            items = value.elts if isinstance(value, ast.List | ast.Tuple) else [value]
            return any(_is_mark(i) for i in items)
    return False


def _strings(func: ast.AST) -> dict[str, str]:
    """Local names bound to a string constant in the function (`info = "SYNO..."`)."""
    return {
        t.id: node.value.value
        for node in ast.walk(func)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for t in node.targets
        if isinstance(t, ast.Name)
    }


def _writes_settings(func: ast.AST, constants: dict[str, str] | None = None) -> bool:
    names = {**(constants or {}), **_strings(func)}

    def text(node: ast.expr) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return names.get(node.id)
        return None

    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        name = callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", "")
        if name in WRITER_TOOLS:
            return True
        values = [text(a) for a in node.args] + [text(k.value) for k in node.keywords]
        if any(v in WRITER_METHODS for v in values):
            return True
        if "set" in values and SCHEDULER in values:
            return True
    return False


def _is_fixture(func: ast.AsyncFunctionDef | ast.FunctionDef) -> bool:
    """`@pytest.fixture`, `@pytest.fixture(...)`, `@pytest_asyncio.fixture` and the like;
    not `@pytest.mark.usefixtures(...)` (#208 pre-QA r3)."""
    for d in func.decorator_list:
        callee = d.func if isinstance(d, ast.Call) else d
        name = callee.attr if isinstance(callee, ast.Attribute) else getattr(callee, "id", "")
        if name in {"fixture", "yield_fixture"}:
            return True
    return False


def _unmarked_writers(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants = {
        t.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for t in node.targets
        if isinstance(t, ast.Name)
    }
    module_marked = _module_marked(tree)
    found = []

    def visit(body: list[ast.stmt], prefix: str, class_marked: bool) -> None:
        for item in body:
            if isinstance(item, ast.ClassDef):
                visit(
                    item.body,
                    f"{prefix}{item.name}::",
                    class_marked or _marked(item.decorator_list),
                )
            elif isinstance(item, ast.AsyncFunctionDef | ast.FunctionDef):
                if not _writes_settings(item, constants):
                    continue
                if _is_fixture(item):
                    # A fixture's write happens before whichever test uses it, wherever that
                    # test runs: the trigger #208 started from. Write settings in a marked test.
                    found.append(f"{path.name}::{prefix}{item.name} (a fixture)")
                elif item.name.startswith("test") and not (
                    module_marked or class_marked or _marked(item.decorator_list)
                ):
                    found.append(f"{path.name}::{prefix}{item.name}")

    visit(tree.body, "", False)
    return found


def test_every_ds_settings_writer_is_marked() -> None:
    paths = sorted(VDSM.glob("test_*.py")) + [VDSM / "conftest.py"]  # shared fixtures too
    unmarked = [name for path in paths for name in _unmarked_writers(path)]
    assert not unmarked, (
        "These vdsm tests write Download Station's settings without "
        "@pytest.mark.ds_config_writes (#208): " + ", ".join(unmarked)
    )


def test_the_guard_sees_a_writer(tmp_path: Path) -> None:
    """The scan finds the shapes a write takes, and only those (#208 pre-QA r2)."""
    source = """
import pytest
INFO = "SYNO.DownloadStation.Info"

@pytest.fixture
async def throttled(c):
    info = "SYNO.DownloadStation.Info"
    await c.request(info, "setserverconfig", version=1)

class TestX:
    async def test_tool(self, c):
        await set_download_config(c, bt_max_download=1)

    async def test_direct(self, c):
        await c.request("SYNO.DownloadStation.Info", "setserverconfig", version=1)

    async def test_module_constant(self, c):
        await c.request(INFO, method="setserverconfig", version=1)

    async def test_scheduler(self, c):
        api = "SYNO.DownloadStation2.Settings.Scheduler"
        await c.request(api, "set", version=1)

    async def test_task_set_is_no_settings_write(self, c):
        await c.request("SYNO.DownloadStation2.Task", "set", version=2)

    async def test_read(self, c):
        await c.request("SYNO.DownloadStation.Info", "getconfig", version=1)

    @pytest.mark.ds_config_writes
    async def test_marked(self, c):
        await set_schedule(c, enabled=True)

    @pytest.mark.ds_config_writes
    @pytest.mark.usefixtures("tmp_path")
    async def test_marked_with_usefixtures(self, c):
        await set_schedule(c, enabled=True)

    @pytest.mark.parametrize("n", [pytest.param(1, marks=pytest.mark.ds_config_writes), 2])
    async def test_one_case_marked(self, c, n):
        await set_schedule(c, enabled=True)
"""
    path = tmp_path / "test_x.py"
    path.write_text(source, encoding="utf-8")
    assert _unmarked_writers(path) == [
        "test_x.py::throttled (a fixture)",
        "test_x.py::TestX::test_tool",
        "test_x.py::TestX::test_direct",
        "test_x.py::TestX::test_module_constant",
        "test_x.py::TestX::test_scheduler",
        "test_x.py::TestX::test_one_case_marked",
    ]
    marked = tmp_path / "test_y.py"
    marked.write_text(
        "import pytest\npytestmark = [pytest.mark.vdsm, pytest.mark.ds_config_writes]\n"
        "async def test_t(c):\n    await set_download_config(c, bt_max_download=1)\n",
        encoding="utf-8",
    )
    assert _unmarked_writers(marked) == []
    # The last assignment counts, as in pytest, an annotated one too (#795 merge review).
    for second in ("pytestmark = pytest.mark.vdsm", "pytestmark: list = [pytest.mark.vdsm]"):
        reassigned = tmp_path / "test_z.py"
        reassigned.write_text(
            "import pytest\npytestmark = pytest.mark.ds_config_writes\n"
            f"{second}\n"
            "async def test_t(c):\n    await set_download_config(c, bt_max_download=1)\n",
            encoding="utf-8",
        )
        assert _unmarked_writers(reassigned) == ["test_z.py::test_t"], second
