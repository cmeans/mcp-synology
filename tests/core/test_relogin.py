"""Why logging in again failed (``core/relogin.py``)."""

from __future__ import annotations

from mcp_synology.core.errors import error_from_code
from mcp_synology.core.relogin import relogin_failure


def _cut_off(cause: BaseException) -> BaseException:
    error = RuntimeError("logging in again failed")
    error.__cause__ = cause
    return error


def test_dsm_text_ending_in_a_period_gets_one() -> None:
    """Pre-QA r2 on #850: the reply puts DSM's text before its own closing parenthesis and
    period, so the text's own period is dropped, never doubled."""
    cause = error_from_code(407, "SYNO.API.Auth")
    cause.args = (f"{cause}.",)
    assert str(cause).endswith(".")
    failure = relogin_failure(_cut_off(cause))
    assert failure.why == f"DSM error 407: {str(cause)[:-1]}"
    assert not failure.why.endswith(".")
