"""core/sizes.py: sizes as people write them."""

from __future__ import annotations

import pytest

from mcp_synology.core.formatting import format_size
from mcp_synology.core.sizes import parse_human_size


class TestParseHumanSize:
    def test_integer_passthrough(self) -> None:
        assert parse_human_size(1024) == 1024

    def test_string_integer(self) -> None:
        assert parse_human_size("1024") == 1024

    def test_bytes(self) -> None:
        assert parse_human_size("500B") == 500

    def test_kilobytes(self) -> None:
        assert parse_human_size("1KB") == 1024

    def test_megabytes(self) -> None:
        assert parse_human_size("500MB") == 500 * 1024**2

    def test_gigabytes(self) -> None:
        assert parse_human_size("2GB") == 2 * 1024**3

    def test_terabytes(self) -> None:
        assert parse_human_size("1.5TB") == int(1.5 * 1024**4)

    def test_case_insensitive(self) -> None:
        assert parse_human_size("500mb") == 500 * 1024**2
        assert parse_human_size("500Mb") == 500 * 1024**2

    def test_decimal_values(self) -> None:
        assert parse_human_size("1.5GB") == int(1.5 * 1024**3)

    def test_with_spaces(self) -> None:
        assert parse_human_size("  500 MB  ") == 500 * 1024**2

    def test_binary_unit_names(self) -> None:
        assert parse_human_size("1KiB") == 1024
        assert parse_human_size("500MiB") == 500 * 1024**2
        assert parse_human_size("2GiB") == 2 * 1024**3
        assert parse_human_size("1.5TiB") == int(1.5 * 1024**4)
        assert parse_human_size("500mib") == 500 * 1024**2

    def test_kb_and_kib_mean_the_same(self) -> None:
        assert parse_human_size("500MB") == parse_human_size("500MiB")

    def test_formatted_size_parses_back(self) -> None:
        # What the tools print (format_size) is accepted as input unchanged.
        for size in (0, 1023, 1536 * 1024**2, int(1.5 * 1024**4), 1024**5, 3 * 1024**5, 1024**6):
            assert parse_human_size(format_size(size)) == size

    def test_invalid_binary_unit(self) -> None:
        for bad in ("500iB", "500KiiB", "500KBi"):
            with pytest.raises(ValueError, match="Invalid size"):
                parse_human_size(bad)

    def test_invalid_input(self) -> None:
        with pytest.raises(ValueError, match="Invalid size"):
            parse_human_size("not_a_size")

    def test_invalid_unit(self) -> None:
        with pytest.raises(ValueError, match="Invalid size"):
            parse_human_size("500EB")

    def test_a_number_too_large(self) -> None:
        for size in ("9" * 400 + "MiB", "9" * 308 + "PiB"):
            with pytest.raises(ValueError, match="too large"):
                parse_human_size(size)
