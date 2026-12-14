"""Tests for core/redaction.py (#143): secrets in URLs never reach tool output or logs.

The passkeys here are made up; they only have the shape of real ones.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from functools import partial
from typing import TYPE_CHECKING

import pytest

from mcp_synology.core.redaction import (
    redact_secrets,
    redact_title,
    redact_tracker,
    redact_uri,
    redact_uri_list,
    redact_url,
    redact_urls,
)

if TYPE_CHECKING:
    from collections.abc import Callable

PASSKEY = "a1B2c3D4e5F6g7H8i9J0"


class TestRedactUrl:
    def test_passkey_path_segment_is_masked(self) -> None:
        url = f"https://tracker.example/announce/{PASSKEY}"
        assert redact_url(url) == "https://tracker.example/announce/***"

    def test_passkey_before_announce_is_masked(self) -> None:
        url = f"http://tracker.example:2710/{PASSKEY}/announce"
        assert redact_url(url) == "http://tracker.example:2710/***/announce"

    def test_query_values_are_masked_and_keys_kept(self) -> None:
        url = f"https://tracker.example/announce.php?passkey={PASSKEY}&uid=42"
        assert redact_url(url) == "https://tracker.example/announce.php?passkey=***&uid=***"

    def test_userinfo_is_masked(self) -> None:
        url = "ftp://alice:s3cret@files.example/pub/ubuntu-24.04.iso"
        assert redact_url(url) == "ftp://***@files.example/pub/ubuntu-24.04.iso"

    def test_fragment_is_dropped(self) -> None:
        assert redact_url("https://h.example/f.iso#token=abc") == "https://h.example/f.iso"

    @pytest.mark.parametrize(
        "url",
        [
            "udp://tracker.opentrackr.org:1337/announce",
            "https://releases.example/ubuntu-24.04.1-desktop-amd64.iso",
            "http://h.example/a/b/some_long_file_name.mkv",
            "https://h.example/abcdefghijklmnopqrstuvwxyz",  # long but no digits
            "https://h.example/12345678901234567890",  # long but no letters
        ],
    )
    def test_ordinary_urls_are_unchanged(self, url: str) -> None:
        assert redact_url(url) == url

    def test_magnet_keeps_hash_and_name_and_redacts_trackers(self) -> None:
        magnet = (
            "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Some+Show"
            f"&tr=https%3A%2F%2Ftracker.example%2Fannounce%2F{PASSKEY}"
            "&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337%2Fannounce"
        )
        result = redact_url(magnet)
        assert PASSKEY not in result
        assert "xt=urn:btih:0123456789abcdef0123456789abcdef01234567" in result
        assert "dn=Some+Show" in result
        assert "tracker.example" in result
        assert "tracker.opentrackr.org" in result

    def test_magnet_web_seed_is_redacted(self) -> None:
        magnet = f"magnet:?xt=urn:btih:{'0' * 40}&ws=https%3A%2F%2Fu%3Ap%40seed.example%2Ff"
        result = redact_url(magnet)
        assert "u%3Ap" not in result and "u:p@" not in result

    def test_empty_and_bare_query_items(self) -> None:
        assert redact_url("https://h.example/a?x=1&&token") == "https://h.example/a?x=***&***"

    def test_unparseable_url_is_fully_masked(self) -> None:
        assert redact_url("http://[::1/announce") == "***"

    def test_url_without_host_is_unchanged(self) -> None:
        assert redact_url("file:///volume1/x.torrent") == "file:///volume1/x.torrent"

    @pytest.mark.parametrize("text", ["Some Show (2024) [1080p]", "", "—", "not a url"])
    def test_non_urls_are_unchanged(self, text: str) -> None:
        assert redact_url(text) == text

    def test_unencoded_tracker_query_in_magnet_is_masked(self) -> None:
        # #144 QA: split on "&", "passkey=" became a top-level magnet key and leaked.
        magnet = (
            f"magnet:?xt=urn:btih:{'0' * 40}&dn=Show"
            f"&tr=https://t.example/announce.php?uid=12&passkey={PASSKEY}"
        )
        result = redact_url(magnet)
        assert PASSKEY not in result
        assert "passkey=***" in result
        assert f"xt=urn:btih:{'0' * 40}" in result and "dn=Show" in result

    def test_magnet_keeps_only_known_safe_keys(self) -> None:
        magnet = f"magnet:?xt=urn:btih:{'0' * 40}&xl=1024&kt=show&x.pe=198.51.100.7:6881&so=0"
        assert redact_url(magnet) == (
            f"magnet:?xt=urn:btih:{'0' * 40}&xl=1024&kt=show&x.pe=***&so=***"
        )

    def test_bare_magnet_item_is_masked(self) -> None:
        # A tracker URL pasted unencoded can leave a bare "&<passkey>" item with no "=".
        magnet = f"magnet:?xt=urn:btih:{'0' * 40}&dn=Show&{PASSKEY}"
        result = redact_url(magnet)
        assert PASSKEY not in result
        assert result == f"magnet:?xt=urn:btih:{'0' * 40}&dn=Show&***"

    def test_token_inside_a_path_segment_is_masked(self) -> None:
        url = f"https://t.example/rss/{PASSKEY}.torrent"
        assert redact_url(url) == "https://t.example/rss/***.torrent"

    def test_path_parameter_values_are_masked(self) -> None:
        url = f"https://h.example/dl/file.iso;jsessionid={PASSKEY}"
        assert redact_url(url) == "https://h.example/dl/file.iso;jsessionid=***"

    def test_separated_token_is_masked(self) -> None:
        # base64url tokens carry - and _, but keep long alphanumeric runs.
        assert redact_url("https://h.example/dl/Ab3dE5fG7hI9jK1lM_x") == "https://h.example/dl/***"

    def test_uuid_segment_is_masked(self) -> None:
        url = "https://h.example/dl/550e8400-e29b-41d4-a716-446655440000/file.iso"
        assert redact_url(url) == "https://h.example/dl/***/file.iso"

    @pytest.mark.parametrize(
        "url",
        [
            "https://h.example/ubuntu-24-04-desktop-amd64",
            "https://h.example/v/Cleddau_Series_1_2026_1080p_WEB.mkv",
        ],
    )
    def test_names_made_of_short_words_are_kept(self, url: str) -> None:
        assert redact_url(url) == url


class TestRedactUrls:
    def test_comma_separated_v1_uri_list(self) -> None:
        text = f"https://a.example/x.iso,https://t.example/announce/{PASSKEY}"
        assert redact_urls(text) == "https://a.example/x.iso,https://t.example/announce/***"

    def test_json_encoded_ds2_url_list(self) -> None:
        text = json.dumps([f"https://t.example/dl?key={PASSKEY}", "magnet:?xt=urn:btih:abc"])
        result = redact_urls(text)
        assert PASSKEY not in result
        assert json.loads(result) == ["https://t.example/dl?key=***", "magnet:?xt=urn:btih:abc"]

    def test_text_without_urls_is_unchanged(self) -> None:
        assert redact_urls("Created 2 task(s).") == "Created 2 task(s)."

    def test_comma_inside_a_url_is_part_of_it(self) -> None:
        # #397: create_download keeps such a comma, so redaction must too; it used to
        # end the match and leave the query unmasked.
        assert redact_urls(f"https://h.example/a,b.iso?token={PASSKEY}") == (
            "https://h.example/a,b.iso?token=***"
        )
        assert json.loads(redact_urls(json.dumps([f"https://h/a,b?k={PASSKEY}"]))) == [
            "https://h/a,b?k=***"
        ]

    def test_v1_list_with_an_escaped_comma(self) -> None:
        text = f"https://h/a\\,b.iso?k={PASSKEY},magnet:?xt=urn:btih:abc"
        assert redact_urls(text) == "https://h/a\\,b.iso?k=***,magnet:?xt=urn:btih:abc"

    @pytest.mark.parametrize("prefix", ["MAGNET:?", "Magnet:?"])
    def test_uppercase_magnet_is_redacted(self, prefix: str) -> None:
        plain = f"{prefix}xt=urn:btih:abc&tr=http://t.example/announce/{PASSKEY}"
        encoded = f"{prefix}xt=urn:btih:abc&tr=http%3A%2F%2Ft.example%2Fa%2F{PASSKEY}"
        for text in (plain, encoded, f"see {plain}, then"):
            assert PASSKEY not in redact_urls(text), text
        assert redact_urls(plain).startswith(prefix)
        # A capitalized magnet after a comma starts a new URL, as in split_uris.
        assert redact_urls(f"https://h/a?k={PASSKEY},{prefix}xt=abc") == (
            f"https://h/a?k=***,{prefix}xt=abc"
        )

    def test_comma_after_a_url_in_prose_stays_outside(self) -> None:
        assert redact_urls(f"see https://h/x?k={PASSKEY}, then") == "see https://h/x?k=***, then"


class TestRedactUri:
    """#824: a URI whose bounds are known (a Download Station task's, the URIs its create
    sends) is parsed as one URL after the free-text scan, so a quoted credential value the scan
    ends at its quote is masked, and nothing the scan masks can show."""

    @pytest.mark.parametrize(
        ("uri", "shown"),
        [
            ('http://h/?password="hunter2"x', "http://h/?password=***"),
            ('http://h/a;_sid="SEC"x', "http://h/a;_sid=***"),
            ('http://h/?password=",SEC"', "http://h/?password=***"),
            ('magnet:?xt=urn:btih:abc&passkey="SEC"x', "magnet:?xt=urn:btih:abc&passkey=***"),
            ('"http://h/?token=SEC"', '"http://h/?token=***"'),
            ("http://u:pw@h/f.iso", "http://***@h/f.iso"),
            ("magnet:?xt=urn:btih:abc&dn=show", "magnet:?xt=urn:btih:abc&dn=show"),
        ],
    )
    def test_a_uri(self, uri: str, shown: str) -> None:
        assert redact_secrets(redact_uri(uri), names=True) == shown

    def test_a_quoted_tracker_in_a_magnet(self) -> None:
        """A regression row: the scan alone masks it, and the parse after it must keep that
        (#824 first dropped a change here that was redundant)."""
        out = redact_uri('magnet:?xt=urn:btih:abc&tr="http://t/a?passkey=SEC"')
        assert "SEC" not in out
        assert "passkey" in out

    @pytest.mark.parametrize(
        "value",
        [
            json.dumps(['http://h/?password="SEC"x', 'magnet:?xt=urn:btih:a&passkey="SEC"x']),
            json.dumps(['http://h/?password="SEC"x']),
            json.dumps(["http://h/?token='SEC'x"]),  # the list still reads as JSON
            json.dumps(["http://h/?token=`a SEC`"]),
            json.dumps(["http://h/?a=b c&token=SEC d"]),  # regression row: the scan masks it
            'http://h/?a=1\\,b&password="SEC"x,http://h2/?token="SEC"y',
        ],
    )
    def test_a_uri_list(self, value: str) -> None:
        assert "SEC" not in redact_secrets(redact_uri_list(value))

    @pytest.mark.parametrize(
        "uris",
        [
            ['http://t/a,b?passkey="Q7secretZ"'],
            ['https://u:p@t/dl/a,b.iso?token="Q7secretZ"'],
            ["http://h/a.iso", 'http://t/a,b?passkey="Q7secretZ"&x=1'],
            ["http://t/a b,c?token='Q7secretZ'"],
        ],
    )
    def test_a_comma_in_a_ds2_uri_doesnt_show_its_credential(self, uris: list[str]) -> None:
        """QA r1 on #858: DS2's list is read before the mask, so a comma in a URI's path no
        longer splits it, and the piece after the comma can't pass as no URL."""
        from mcp_synology.core.client import _log_safe

        for value in (json.dumps(uris), ",".join(u.replace(",", "\\,") for u in uris)):
            shown = redact_secrets(repr(_log_safe({"url": value, "uri": value})))
            assert "Q7secretZ" not in shown, shown

    @pytest.mark.parametrize("odd", ["\xa0", "\u2028", "\x0b", "\t", "\n"])
    def test_an_unprintable_character_in_userinfo_doesnt_show_the_password(self, odd: str) -> None:
        """Pre-QA r5 on #858: ``urlsplit`` dropped ``#x@nas.example/f``, and with it the ``@``
        the log's userinfo rule needed. A URI that isn't printable is shown as its scheme."""
        from mcp_synology.core.client import _log_safe

        uri = f"https://john.doe:hunter22{odd}#x@nas.example/f"
        for value in (uri, json.dumps([uri])):
            shown = redact_secrets(repr(_log_safe({"uri": value, "url": value})))
            assert "hunter22" not in shown, shown
        assert "hunter22" not in redact_secrets(redact_uri(uri), names=True)

    def test_a_list_nested_past_pythons_limit_is_still_masked(self) -> None:
        """Pre-QA r6 on #858: `json.loads` raised RecursionError out of `_log_safe`, so
        `create_download` failed before sending anything."""
        from mcp_synology.core.client import _log_safe

        shown = redact_secrets(repr(_log_safe({"uri": "[" * 5000 + "http://u:pw@h/?password=x"})))
        assert "pw@" not in shown and "password=x" not in shown

    def test_a_v1_list_splits_only_at_unescaped_commas(self) -> None:
        """A v1 list split at the escaped commas too showed short values the whole-value scan
        masked (pre-QA r6's mutant)."""
        from mcp_synology.core.client import _log_safe

        value = "https://u:p@h/a\\,b?id=\u79d8\u5bc6,https://h/x\\,y#k=Ab1"
        shown = redact_secrets(repr(_log_safe({"uri": value})))
        assert "\u79d8" not in shown and "Ab1" not in shown, shown

    def test_a_word_in_any_script_the_whole_scan_hid_stays_hidden(self) -> None:
        """An earlier URI's unclosed quote runs on through the next one in the whole value's
        scan; the next one, read alone, would show its fragment (pre-QA r6)."""
        from mcp_synology.core.client import _log_safe

        uris = ['http://h/p a?api_key="vZq', "udp://?h/f.iso#pwd=\u0436\u043d\u0436\u0449"]
        shown = redact_secrets(repr(_log_safe({"uri": ",".join(uris)})))
        assert "\u0436\u043d\u0436\u0449" not in shown, shown

    @pytest.mark.parametrize(
        "uri",
        [
            "https://john:pa@ss\u00e9word?@nas.example/f.iso",
            "https://john:p@ssw\u00f6rd/x@nas.example/f",
            "https://john:p@ssw\u00f6rd#1@nas.example/f",
            "ftp://anna:caf\u00e9@caf\u00e9?@ftp.example/a.iso",
            "https://john:p@ssw\U0001d5ccrd#1@nas.example/f",  # a surrogate pair in JSON
        ],
    )
    def test_a_non_ascii_password_in_a_ds2_list_stays_hidden(self, uri: str) -> None:
        """DS2's list is sent ASCII-escaped (`json.dumps`), so the whole-value check read
        `ss\\u00e9word` as two short words and missed it in the decoded URI (pre-QA r7)."""
        from mcp_synology.core.client import _log_safe

        shown = redact_secrets(repr(_log_safe({"url": json.dumps([uri])})))
        assert f'{uri.split(":")[0]}://***"]' in shown, shown

    @pytest.mark.parametrize(
        ("uri", "expected"),
        [
            ("magnet:?xt=urn:btih:abc&dn=a\xa0b", "magnet:?***"),
            ("https://h/a\u00adb.iso", "https://h/a\u00adb.iso"),  # a soft hyphen draws nothing
            ("magnet:?xt=urn:btih:abc&dn=\U0001f469\u200d\U0001f4bb", None),
        ],
    )
    def test_only_whitespace_and_controls_hide_a_uri(self, uri: str, expected: str | None) -> None:
        """Pre-QA r6: a format character ends neither reading, so the URI is shown."""
        shown = redact_uri(uri)
        assert shown == (expected if expected is not None else uri), shown

    @pytest.mark.parametrize(
        "uri",
        [
            "magnet:?xt=urn:btih:abc&tr=http://u:p@t.example/a\ud800",
            "magnet:?xt=urn:btih:abc&tr=http://t.example/a\ud800?passkey=1",
        ],
    )
    def test_a_lone_surrogate_doesnt_stop_create_download(self, uri: str) -> None:
        """Pre-QA r8: DS2's list read first put a lone surrogate into the parse's quoting,
        which raised UnicodeEncodeError out of `_log_safe` before the request was sent. A
        magnet's tracker URL holding one is now masked where it's quoted (QA r1 on #912)."""
        from mcp_synology.core.client import _log_safe

        shown = redact_secrets(repr(_log_safe({"url": json.dumps([uri])})))
        assert "u:p@" not in shown and "passkey=1" not in shown, shown

    def test_a_word_after_a_backslash_stays_hidden(self) -> None:
        """Pre-QA r8: a backslash took the character after it, so a 4-character word after
        one was read as 3 and missed."""
        from mcp_synology.core.client import _log_safe

        value = (
            "http://h.example/thunder?tr='udp://t.example/ann?passkey=abcdefgh,"
            "thunder://user:\\Z5cw#MxVPs@h.example/p/q"
        )
        shown = redact_secrets(repr(_log_safe({"uri": value})))
        assert "Z5cw" not in shown and "MxVPs" not in shown, shown

    def test_a_line_break_in_userinfo_stays_masked_in_the_log(self) -> None:
        """Pre-QA r3: ``urlsplit`` drops a tab or line break, which turned this userinfo into a
        host and port the log's full pass left alone."""
        for value in ("udp://u?\n:SEKRET#@h}Z/p", "https://u\t:SEKRET?@h/p"):
            assert "SEKRET" not in redact_secrets(repr({"uri": redact_uri_list(value)}))

    def test_a_clean_list_keeps_its_shape(self) -> None:
        value = json.dumps(["http://h/a.iso", "http://u:p@h2/b.iso"])
        assert json.loads(redact_uri_list(value)) == ["http://h/a.iso", "http://***@h2/b.iso"]

    def test_nothing_the_free_text_scan_masks_shows(self) -> None:
        """A seeded fuzz of URI shapes (#809's lesson: a scan's edge cases are found by
        generation, not by listing): every secret the scan alone masks stays masked, in the
        reply (names pass) and the log record (full pass)."""
        import random

        rng = random.Random(824)
        schemes = ["http://", "https://", "ftp://", "magnet:?", "thunder://", "ed2k://"]
        keys = ["password", "token", "passkey", "api_key", "_sid", "secret", "a", "tr", "dn"]
        seps = ["?", "&", ";", "#", "/", ",", "\\,", " ", "&amp;"]
        quotes = ['"', "'", "", '\\"', "%22", "\u201c", "`"]
        hosts = ["h", "u:SECU@h", "h:8080", "[::1]", "u@h"]
        filler = ["x", "", " ", "=", "?", "&", ";", ",", '"', "'", "/", "%20", "\\", "#", "@"]
        filler += ["\t", "\n", "\r", "?\n:", "\xa0", "\u2028", "\x0b", "\xa0#x@"]

        def uri() -> str:
            s = rng.choice(schemes)
            out = "magnet:?xt=urn:btih:abc" if s == "magnet:?" else s + rng.choice(hosts) + "/p"
            for i in range(rng.randint(1, 4)):
                q = rng.choice(quotes)
                close = rng.choice([q, "", q + rng.choice(filler)])
                val = rng.choice([f"SEC{i}Z", f"{q}SEC{i}Z{close}", f"{q}a SEC{i}Z{close}"])
                out += f"{rng.choice(seps)}{rng.choice(keys)}={val}" + rng.choice(filler)
            return out

        secrets = [f"SEC{i}Z" for i in range(4)] + ["SECU"]
        for _ in range(3000):
            u = uri()
            line = redact_secrets(redact_uri(u), names=True)
            scan = redact_secrets(redact_urls(u), names=True)
            assert not [s for s in secrets if s in line and s not in scan], u
            for value in (json.dumps([u, uri()]), ",".join([u, uri()])):
                # As the log formatter reads them: the record's repr, a line break escaped.
                logged = redact_secrets(repr({"uri": redact_uri_list(value)}))
                scan = redact_secrets(repr({"uri": redact_urls(value)}))
                assert not [s for s in secrets if s in logged and s not in scan], value


class TestRedactTracker:
    """#824 pre-QA r2: neither reading of a tracker URL masks every shape the other does, so it
    shows the URL only where both agree, and only its scheme otherwise."""

    @pytest.mark.parametrize(
        ("url", "shown"),
        [
            ("http://t.example/announce", "http://t.example/announce"),
            ("udp://t.example:80/announce", "udp://t.example:80/announce"),
            ("https://t.example/announce?passkey=SECRET", "https://t.example/announce?passkey=***"),
            ('http://t.example/announce#passkey="SECRET"', "http://***"),
            ("udp://t.example:80/announce#auth='SECRET'", "udp://***"),
        ],
    )
    def test_a_tracker(self, url: str, shown: str) -> None:
        assert redact_tracker(url) == shown

    def test_nothing_either_reading_masks_shows(self) -> None:
        import random

        rng = random.Random(8242)
        schemes = ["http://", "https://", "udp://", "wss://"]
        keys = ["passkey", "token", "auth", "a", "uk", "_sid"]
        seps = ["?", "&", ";", "#", "/", " "]
        quotes = ['"', "'", ""]
        secrets = [f"SEC{i}Z" for i in range(3)] + ["SECU"]
        for _ in range(3000):
            url = rng.choice(schemes) + rng.choice(["h", "u:SECU@h", "h:80"]) + "/announce"
            for i in range(rng.randint(1, 3)):
                q = rng.choice(quotes)
                url += f"{rng.choice(seps)}{rng.choice(keys)}={q}SEC{i}Z{rng.choice([q, ''])}"
                url += rng.choice(["", "x", " ", "#", "/"])
            shown = redact_secrets(redact_tracker(url), names=True)
            for reading in (redact_url(url), redact_uri(url)):
                masked = redact_secrets(reading, names=True)
                assert not [s for s in secrets if s in shown and s not in masked], url


class TestRedactTitle:
    """DSM titles an HTTP task with the URL's tail, query string included (#144)."""

    def test_query_tail_from_a_url_title_is_masked(self) -> None:
        # Seen live on vdsm: a FileStation download link titled with its session id.
        assert redact_title(f"ds-source.bin&_sid={PASSKEY}") == "ds-source.bin&_sid=***"

    def test_question_mark_query_is_masked(self) -> None:
        assert redact_title(f"file.iso?token={PASSKEY}&x=1") == "file.iso?token=***&x=***"

    def test_path_parameter_in_title_is_masked(self) -> None:
        assert redact_title(f"file.bin;jsessionid={PASSKEY}") == "file.bin;jsessionid=***"

    def test_full_url_title_is_redacted(self) -> None:
        title = f"https://t.example/dl/{PASSKEY}/file.iso"
        assert redact_title(title) == "https://t.example/dl/***/file.iso"

    @pytest.mark.parametrize(
        "title",
        [
            "Cleddau Series 1 (2026) 1080p",
            "Tom & Jerry (1940)",
            "Mrs Biggs  (2012) 720p",
            "Cleddau_Series_1_2026_1080p_WEB",  # token-shaped, but a name: kept
            "a=b c",
        ],
    )
    def test_ordinary_titles_are_unchanged(self, title: str) -> None:
        assert redact_title(title) == title

    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            (f"{PASSKEY}.torrent", "***.torrent"),  # private tracker's .torrent link (QA, #144)
            (f"{PASSKEY}.iso", "***.iso"),
            (f"file-{PASSKEY}.bin&_sid={PASSKEY}", "***.bin&_sid=***"),  # whole run, as in a path
            ("ubuntu-24.04-desktop-amd64.iso", "ubuntu-24.04-desktop-amd64.iso"),
        ],
    )
    def test_url_derived_title_masks_tokens(self, title: str, expected: str) -> None:
        # An HTTP/FTP/NZB task's title is the URL's last segment, so a token in it is
        # the same secret redact_url masks in the URI.
        assert redact_title(title, url_derived=True) == expected

    def test_bt_title_keeps_token_shaped_names(self) -> None:
        assert redact_title(f"{PASSKEY}.torrent") == f"{PASSKEY}.torrent"


# --- #514 PR 1: the shared adversarial table ---
#
# Each row is text holding a credential and that credential. Both
# `redact_urls` (the Download Station sites) and `redact_secrets` (the narrow pass for every
# sink) must mask it; `redact_urls` masks more, so only the credential's absence is shared.

CREDENTIAL_ROWS = [
    # URL userinfo with a character urlsplit or the URL match stops at (#458).
    pytest.param("https://user:CAN/ARY02@h.example/x", "CAN/ARY02", id="userinfo-slash"),
    pytest.param("https://user:CANARY#03@h.example/x", "CANARY#03", id="userinfo-hash"),
    pytest.param("https://user%3ACANARY04@h.example/x", "CANARY04", id="userinfo-percent-encoded"),
    pytest.param("https://user:p@ss:CANARY05@h.example/x", "p@ss:CANARY05", id="userinfo-with-at"),
    pytest.param(
        "error for http://admin:CANARY06@10.0.0.2:5000/webapi", "CANARY06", id="userinfo-in-prose"
    ),
    # Wrapped download links hide a whole URL (#458).
    pytest.param(
        "thunder://QUFodHRwOi8vdTpDQU5BUlkwN0BoL3haWg==",
        "QUFodHRwOi8vdTpDQU5BUlkwN0BoL3haWg",
        id="thunder",
    ),
    pytest.param(
        "Flashget://W0ZMQVNIR0VUXUNBTkFSWTA4W0ZMQVNIR0VUXQ==&1",
        "W0ZMQVNIR0VUXUNBTkFSWTA4W0ZMQVNIR0VUXQ",
        id="flashget",
    ),
    pytest.param("qqdl://Q0FOQVJZMDk=", "Q0FOQVJZMDk", id="qqdl"),
    # A comma followed by a scheme-like word splits a URL (#466).
    pytest.param("https://h/dl?files=a,b://c&token=CANARY10", "CANARY10", id="comma-scheme-split"),
    pytest.param("ftp://h/a,ED2K:foo?token=CANARY11", "CANARY11", id="comma-ed2k-split"),
    # Known credential parameters.
    pytest.param("https://h/entry.cgi?api=x&passwd=CANARY12", "CANARY12", id="passwd-param"),
    pytest.param("https://h/entry.cgi?_sid=CANARY13&api=x", "CANARY13", id="sid-param"),
    pytest.param("https://h/x?SynoToken=CANARY14", "CANARY14", id="synotoken-param"),
    pytest.param(
        "https://tracker.example/announce?passkey=CANARY15", "CANARY15", id="passkey-param"
    ),
    # Userinfo longer than the scan's 256-character window: a long token as the password.
    pytest.param(
        "https://user:eyJ" + "a" * 300 + "CANARY16@nas.example/x",
        "aaaaCANARY16",
        id="long-userinfo",
    ),
]


@pytest.mark.parametrize(("text", "secret"), CREDENTIAL_ROWS)
@pytest.mark.parametrize("redact", [redact_urls, redact_secrets], ids=["urls", "secrets"])
def test_a_credential_never_survives(redact: object, text: str, secret: str) -> None:
    assert callable(redact)
    assert secret in text
    out = redact(text)
    assert secret not in out, out
    # Nor any part of a password split by a character the pass might stop at.
    assert not any(part in out for part in re.split(r"[\s/#@:]", secret) if len(part) > 3), out


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://user:CAN/ARY02@h.example/x", "https://***@h.example/x"),
        ("thunder://QUFodHRw", "thunder://***"),
        ("qqdl://Q0FOQVJZMDk=", "qqdl://***"),
        ("POST entry.cgi?passwd=CANARY12&account=me", "POST entry.cgi?passwd=***&account=me"),
        ('{"passwd": "CANARY", "account": "me"}', '{"passwd": "***", "account": "me"}'),
        ('{"SynoToken":"CA\\"NARY"}', '{"SynoToken":"***"}'),
        ("&_sid=CANARY&x=1", "&_sid=***&x=1"),
        ("https://h/x?token=CANARY&access_token=C2", "https://h/x?token=***&access_token=***"),
    ],
)
def test_redact_secrets_masks_only_the_credential(text: str, expected: str) -> None:
    assert redact_secrets(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        # A Photos share link: its passphrase is what the user asked for (#514 Q1).
        "https://nas.example:5001/mo/sharing/aB3xY9kQ2mN7pL4r",
        # File names, task IDs, plain paths and other replies' text.
        "/video/Season.2024.1080p.WEBRip.x265-ABCDEFGH12345678.mkv",
        "Handle: `delete:FileStation_Delete_1a2b3c4d5e6f7a8b`",
        "dbid_4127 finished",
        # An `@` in a URL's path, a port before a path, an email address in prose.
        "see https://medium.com/@someone/post and https://h.example:8080/@x",
        "contact bob@example.com or http://a.example/x and mail me: bob@c.example",
        # Query values that aren't credentials, and a word that ends in a key's name.
        "https://h.example/dl?file=a.iso&insid=1&passwordless=true",
        "Tom & Jerry: sid and nancy",
        # A key that starts a path segment is a file name (#514 PR 1, decided in pre-QA r3).
        "/share/token=abc/sub/file.txt",
        "| /docs/sid=1/report.pdf |",
        "/share/my-token=abc/file.txt",
        "/share/v1.token=abc/file.txt",
        "/home/x/.token=abc/y",
        "",
    ],
)
def test_redact_secrets_keeps_what_isnt_a_credential(text: str) -> None:
    assert redact_secrets(text) == text


def test_redact_url_masks_a_query_glued_to_the_host() -> None:
    """After a comma split a URL, its query can land after the host (#466)."""
    assert redact_url("b://c&token=CANARY") == "b://c&token=***"
    assert redact_url("https://h;sid=CANARY/a") == "https://h;sid=***/a"
    assert redact_url("https://h.example:5001/x") == "https://h.example:5001/x"
    assert redact_url("http://[::1]:5000/x") == "http://[::1]:5000/x"


def test_an_opaque_link_has_its_query_masked() -> None:
    assert redact_url("ed2k:foo?token=CANARY&x=1") == "ed2k:foo?token=***&x=***"
    # A fragment is dropped, as a `://` URL's is.
    assert redact_url("ed2k:foo#token=CANARY") == "ed2k:foo"
    assert redact_url("not a url?x=1") == "not a url?x=1"
    # Only ed2k is opaque: other text with a colon is returned as it is.
    assert redact_url("Note:Track#1") == "Note:Track#1"
    assert redact_url("C:\\a?b") == "C:\\a?b"


# Inputs that took seconds with unbounded patterns (#465: 60,000 letters before a `://` took
# 2.9 s), or that could if a pattern were unbounded: each must finish well inside a bound that
# allows for a loaded CI runner.
LONG_INPUTS = [
    pytest.param("a" * 60_000 + "://", id="letters-then-scheme"),
    pytest.param("a+" * 30_000, id="scheme-characters"),
    pytest.param("://@" * 200_000, id="scheme-at-runs"),
    pytest.param("cookie: " * 7_500, id="cookie-runs"),
    pytest.param("Cookie: " + 'id="' * 20_000, id="cookie-quote-runs"),
    # Names mode looked back over the whole line for each header (pre-QA r5 on #681).
    pytest.param("a x-syno-token: b " * 50_000, id="headers-on-one-line"),
    pytest.param("a Cookie: x' " * 50_000, id="cookies-on-one-line"),
    pytest.param("Cookie: " + 'a="b' * 30_000, id="cookie-unclosed-quotes"),
    # Just under `_MORE_MASKED_MAX_TEXT`, so #823's added readings and their check run (pre-QA
    # r4 on #823: every input above was longer, and skipped them).
    pytest.param("http://h/?token=\u201ca b\u201d " * 700, id="823-curly-values"),
    pytest.param('{"u": "http://h/?token=\\"a b\\" "} ' * 450, id="823-json-escaped-values"),
    pytest.param("f.bin?sid=`a b`&q='c d' " * 650, id="823-backtick-and-title-values"),
    pytest.param('Cookie: id="a;b"; sid="c;d" ' * 550, id="823-cookie-values"),
    pytest.param('cookie:"' + "\\" * 50_000, id="cookie-backslashes"),
    pytest.param("x://a" + ",a" * 30_000, id="commas"),
    pytest.param("x://a" + (", " + " " * 40) * 1_500, id="spaces-after-commas"),
    pytest.param('"passwd": "' + "a" * 60_000, id="unterminated-json"),
    pytest.param("?passwd=" + "a" * 60_000, id="long-parameter"),
    pytest.param("https://u:p@h/x?a=1 " * 5_000, id="many-urls"),
    pytest.param("https://h/" + "@" * 60_000, id="at-run"),
    pytest.param(("https://a@" + "b@" * 60 + " ") * 500, id="ats-after-userinfo"),
    # Names mode's URL match runs past quoted values (#809).
    pytest.param("http://h/?a=" + '"b"' * 30_000, id="quoted-values"),
    pytest.param("http://h/?a=" + '"=' * 30_000, id="quotes-and-equals"),
    pytest.param("http://h/?a=1" + '&token="x"' * 20_000, id="quoted-credentials"),
    pytest.param("http://h/?a=1" + '&token="' * 20_000, id="unclosed-credentials"),
    pytest.param("https://u:" + "p@" * 60_000 + "h/x", id="one-long-password-of-ats"),
]


@pytest.mark.parametrize("text", LONG_INPUTS)
@pytest.mark.parametrize(
    "redact",
    [redact_urls, redact_secrets, partial(redact_secrets, names=True), redact_title],
    ids=["urls", "secrets", "names", "title"],
)
def test_long_inputs_take_linear_time(redact: object, text: str) -> None:
    # This process's CPU time, and the best of up to three runs: one wall-clock run under
    # `-n auto` on a shared CI runner took 1.07 s where it takes about 0.25 s (#826). A
    # quadratic pattern takes far longer every time (#465, #681).
    assert callable(redact)
    took = []
    for _ in range(3):
        started = time.process_time()
        redact(text)
        took.append(time.process_time() - started)
        if took[-1] < 1.0:
            return
    raise AssertionError(f"each run took over 1 s of CPU time: {took}")


# Each builds a URI list of n items: long ones must take linear time in n.
_URI_LISTS = [
    pytest.param(
        lambda n: json.dumps([f"http://h/{i}?token={i:040x}" for i in range(n)]),
        id="ds2-hidden-words",
    ),
    pytest.param(
        lambda n: ",".join(f"http://h/{i}?token={i:040x}" for i in range(n)),
        id="v1-hidden-words",
    ),
    pytest.param(
        lambda n: "http://h/x?a=1" + "".join(f"&token={i:040x}" for i in range(n)),
        id="one-long-uri",
    ),
]


@pytest.mark.parametrize("build", _URI_LISTS)
@pytest.mark.parametrize("redact", [redact_uri_list, redact_uri], ids=["uri-list", "uri"])
def test_long_uri_lists_take_linear_time(
    redact: Callable[[str], str], build: Callable[[int], str]
) -> None:
    """Pre-QA r6 on #858: the hidden-word check compared each word by substring, quadratic in
    a list of many credentials, and `_log_safe` runs on every request. The two lists of
    hidden words (`uri-list-ds2-hidden-words`, `uri-list-v1-hidden-words`) guard that check.
    The others guard general linearity: the `uri-*` cases don't reach it, and
    `uri-list-one-long-uri` reaches it once, for one URI, so a substring compare grows it only
    to 6x-8x (pre-QA r3 on #864). Measured as growth, not against a fixed time
    (#864): under CI's coverage run on a slow runner, the linear code took 1.2 s of CPU time
    for 5,000 URIs, over the 1 s limit the other inputs here use.

    4x the items must take under 8x the time, halfway between linear's 4x and quadratic's 16x;
    no fixed allowance is added, as the smallest run here takes 10 ms or more. Each size's time
    is this process's CPU time, the best of three runs (the least, as `timeit` advises), taken
    in turn with the other size's as the scrubber's guard does, so a burst of load over one
    size's runs alone can't skew the ratio (pre-QA r1 on #864). 2,500 against 10,000, not
    1,250 against 5,000: coverage slows the linear Python part but not a substring compare done
    in C, and at the smaller sizes such a quadratic compare grew only 7.2x on the DS2 list
    under coverage; at these it grows 10.5x there and 13.2x on the v1 list. Measured on the
    linear code (pre-QA r2 on #864): the lists grow about 4x; one long URI about 5.2x under
    coverage and 5.9x to 6.4x without, a step at these sizes (about 4x at a quarter of them,
    4.4x to 4.8x at four times them)."""
    small_in, large_in = build(2_500), build(10_000)

    def took(text: str) -> float:
        started = time.process_time()
        redact(text)
        return time.process_time() - started

    took(build(250))
    small = large = float("inf")
    for _ in range(3):
        small = min(small, took(small_in))
        large = min(large, took(large_in))
    assert large < 8 * small, (
        f"10,000 took {large:.3f} s, 2,500 {small:.3f} s: {large / small:.1f}x"
        " (CPU time, best of 3)"
    )


# --- #514 PR 1, pre-QA: userinfo next to other `@`s, false positives, key forms ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The first `@` followed by a whole host ends userinfo; a later `@` keeps the host.
        ("https://u:pw@medium.com/@someone/post", "https://***@medium.com/@someone/post"),
        ("https://u:pw@h.example:8080/@x", "https://***@h.example:8080/@x"),
        (
            "see https://user:pw@h.example/a and mail bob@c.example",
            "see https://***@h.example/a and mail bob@c.example",
        ),
        # A password holding `@` ends at the `@` before the host.
        ("https://user:p@ss:CANARY05@h/x", "https://***@h/x"),
        # A URL holds no whitespace (RFC 3986): the scan ends at it, so prose after a host, a
        # port included, is never userinfo.
        ("https://us er:pw@h/x", "https://us er:pw@h/x"),
        (
            "Cannot reach https://nas.local:5001 now, ask admin@example.com",
            "Cannot reach https://nas.local:5001 now, ask admin@example.com",
        ),
        (
            "http://10.0.0.2:5000 timed out; mail it@corp.com",
            "http://10.0.0.2:5000 timed out; mail it@corp.com",
        ),
        ("https://h:5001, see a@b.c", "https://h:5001, see a@b.c"),
        # The scan ends where the URL does: a quote, `<`, `>`, or a comma before another URI
        # (pre-QA r5 on #514), so JSON and URI lists after a host aren't its userinfo.
        (
            '{"url":"https://nas.local:5001","owner":"admin@example.com"}',
            '{"url":"https://nas.local:5001","owner":"admin@example.com"}',
        ),
        (
            "https://mirror.example,magnet:?xt=urn:btih:abc&dn=Show@Group",
            "https://mirror.example,magnet:?xt=urn:btih:abc&dn=Show@Group",
        ),
        ("https://nas,ftp://u:p@h/x", "https://nas,ftp://***@h/x"),
        # A backslash before `@` reads as `/` to a browser: not userinfo (WHATWG).
        # A backslash before `@` (not a JSON escape) makes the host ambiguous (WHATWG reads it as
        # `/`): the whole authority is masked, never left as it is (QA round 1 on #680).
        ("https://evil.example\\@nas.local/x", "https://***/x"),
        ("https://evil.com:443\\@nas.local/", "https://***/"),
        ("https://evil.com:\\@nas.local/", "https://***/"),
        ("file://C:\\Users\\me@corp\\x", "file://***"),
        # An escaped backslash (`\\\\`) is a JSON escape too: one character of the user name.
        ('"https://CORP\\\\j:pw@h.example/x"', '"https://***@h.example/x"'),
        ("ftp://CORP\\jdoe:S3cr3tPw@ftp.example/x", "ftp://***/x"),
        # A JSON escape is one character of the user name (`json.dumps` of a URI list).
        (
            '["https://j\\u00f6rg:S3cr3tPw@nas.example/file.iso"]',
            '["https://***@nas.example/file.iso"]',
        ),
        # A port that's only a colon.
        ("https://u:p@h:/x", "https://***@h:/x"),
        # A comma inside a password is part of the URL.
        ("https://u:p,w@h/x", "https://***@h/x"),
        ("https://admin:p@ss,1@nas/x", "https://***@nas/x"),
        # A password holding `@` before an `@` in the path: the first whole host counts.
        ("https://u:p@x@h.example/@name", "https://***@h.example/@name"),
        (
            "See https://example.com. Note: write to bob@example.org",
            "See https://example.com. Note: write to bob@example.org",
        ),
        (
            "Cannot reach https://nas.local now: ask admin@example.com",
            "Cannot reach https://nas.local now: ask admin@example.com",
        ),
        # An IPv6 host's colons aren't userinfo's; a password before one is.
        ("https://[::1]:5001/photo/@name", "https://[::1]:5001/photo/@name"),
        ("https://u:pw@[::1]:5001/x", "https://***@[::1]:5001/x"),
        # A Windows drive isn't a user name.
        ("file://C:/Users/me@corp/x", "file://C:/Users/me@corp/x"),
        # Prose after a bare host: neither "nas.local, contact" nor another URL is userinfo.
        (
            "Failed to reach https://nas.local, contact: admin@example.com",
            "Failed to reach https://nas.local, contact: admin@example.com",
        ),
        ("http://nas.local then ftp://u:p@h/x", "http://nas.local then ftp://***@h/x"),
        # The scan stays on one line: a password can't span a line break.
        ("https://user:pw\nd@h/x", "https://user:pw\nd@h/x"),
    ],
)
def test_userinfo_ends_at_the_right_at(text: str, expected: str) -> None:
    assert redact_secrets(text) == expected
    assert redact_urls(text) == expected


def test_a_password_with_a_space_isnt_masked() -> None:
    """A known limit, kept open on #458: a URL can't hold a space (RFC 3986), and reading past
    one read prose as userinfo and showed the wrong host (pre-QA rounds 2 to 4 on #514)."""
    assert redact_secrets("https://user:pw d@h/x") == "https://user:pw d@h/x"


def test_a_password_holding_many_ats_is_still_masked() -> None:
    """The forward scan gives up after `_USERINFO_TRIES` `@`s; the fallback from the last `@`
    still finds the host."""
    assert redact_secrets("https://u:" + "p@" * 9 + "q@h/x") == "https://***@h/x"


@pytest.mark.parametrize(
    "text",
    [
        "https://h/dl/a,b://c/x&token=CANARY3",
        "ftp://h/a,ED2K:foo&token=CANARY2",
        # A scheme longer than the 32 characters a URL match takes: no split, the item is in
        # the path, and masked there.
        "ftp://h/a," + "b" * 40 + "://c&token=CANARY1",
    ],
)
def test_a_query_that_lost_its_question_mark_is_masked(text: str) -> None:
    """#466: after a comma split, `&key=value` lands in a path or an opaque link."""
    assert "CANARY" not in redact_urls(text)
    assert "CANARY" not in redact_secrets(text)


@pytest.mark.parametrize(
    "text",
    [
        # A file or prose that names a wrapped scheme isn't a link (pre-QA on #514).
        "/music/AC-DC/Thunder:Struck.mp3",
        "Weather: thunder: storms",
        "xthunder://QUFB",
        "AC_thunder:Struck",
        "Thunder:Live",
        "qqdl:Mix2024",
        "Rename failed: 'Thunder:Live' already exists",
        # `key=value` outside query or form syntax is a name (pre-QA r6 on #514).
        "sid=1.pdf",
        "Report password=draft.docx",
        "token=2024",
        "x-api-key=S",
        # A paging cursor and Dev's fixed device label aren't credentials (QA round 1 on #680).
        "?page_token=abc&next_token=d",
        "?next_page_token=b&cursor_token=c&continuation_token=d",
        "?device_name=MCPSynology",
        # ed2k without `//` is a link only right after a comma (pre-QA r7 on #514).
        "Not found: /music/My ed2k:Song#1.mp3",
        "/x/Best of ed2k:Hits?vol=2.mp3",
        # A cookie's `uid` isn't its `id`.
        "Cookie: lang=en; uid=1; x=1",
        "thunder:///x",
        # An IDN host is a host.
        "https://bücher.example/announce",
        # An ed2k link's `|file|name|size|hash|` is public, like a magnet's `xt`.
        "ed2k://|file|ubuntu-24.04.iso|5000000000|31D6CFE0D16AE931B73C59D7E0C089C0|/",
        # A bare host before prose punctuation.
        "(see https://nas.local)",
        "https://nas.local).",
        "https://nas.local:5001)",
        # An opaque scheme after a `/` is part of a path (a file name), not a link.
        "/music/ed2k:foo?x=1.mp3",
        # IPvFuture brackets hold no colon, and still aren't userinfo.
        "https://[v1.fe80]/@name",
    ],
)
def test_names_that_look_like_links_are_kept(text: str) -> None:
    assert redact_secrets(text) == text
    assert redact_urls(text) == text


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # Without `//` it isn't a link (real Thunder, FlashGet and QQDL links always have one).
        ("qqdl:Q0FOQVJZMDk=", "qqdl:Q0FOQVJZMDk="),
        ("thunder://QUFodHRw", "thunder://***"),
        ("thunder://***", "thunder://***"),
        ("Thunder:Struck.mp3", "Thunder:Struck.mp3"),
        # Punctuation after a `//` link ends it (a sentence, a Markdown link).
        ("thunder://QUFodHRw=.", "thunder://***."),
        ("thunder://QUFodHRw=)", "thunder://***)"),
    ],
)
def test_redact_url_masks_a_wrapped_link_once(url: str, expected: str) -> None:
    assert redact_url(url) == expected
    assert redact_urls(f"uri={url}") == f"uri={expected}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{'passwd': 'CANARY'}", "{'passwd': '***'}"),
        ("?refresh_token=CANARY&x=1", "?refresh_token=***&x=1"),
        ("&user_password=CANARY", "&user_password=***"),
        ("X-SYNO-Token: CANARY", "X-SYNO-Token: ***"),
        # Longer than any cap: masked whole, not left as it is.
        ('{"token": "' + "A" * 5000 + 'TAIL"}', '{"token": "***"}'),
        # Unterminated, to the line's end.
        ('{"passwd": "CANARY', '{"passwd": "***'),
        # A number, decimals and exponents too.
        ('{"otp_code": 123456}', '{"otp_code": ***}'),
        ('{"passwd": 1.5e3}', '{"passwd": ***}'),
        # Logs mask a member whatever follows it (pre-QA r5 on #681): names mode keeps these.
        ("'token': 5.txt", "'token': ***txt"),
        ('"passwd": "hunter2" and more', '"passwd": "***" and more'),
        ("'passwd': 'x' -> failed", "'passwd': '***' -> failed"),
        ('"otp_code": 123456 (2FA)', '"otp_code": *** (2FA)'),
        # Pydantic's truncated repr of a login's parameters.
        (
            "input_value={'passwd': 'S3cr3tPassw0r...ice_name': 'abcdefghij'}",
            "input_value={'passwd': '***': 'abcdefghij'}",
        ),
        ("{'token': 5, 'a': 1}", "{'token': ***, 'a': 1}"),
        # A header or cookie value is masked to its end in logs, brackets included (pre-QA r6).
        ("Cookie: passwd=ab}cd; x=1", "Cookie: passwd=***; x=1"),
        ("X-SYNO-Token: ab]cd", "X-SYNO-Token: ***"),
        ('{"passwd": "x" }', '{"passwd": "***" }'),
        # An unterminated value ending in an escaped quote keeps one quote.
        ('{"passwd": "a\\"', '{"passwd": "***'),
        # DSM's 2FA device token in a login reply, and the session as its `id` cookie.
        ('{"data": {"did": "DEVTOKEN", "sid": "S1"}}', '{"data": {"did": "***", "sid": "***"}}'),
        ("Cookie: lang=en; id=SESSION; x=1", "Cookie: lang=en; id=***; x=1"),
        # Every credential item of a cookie, in a header line, a dict repr or JSON (QA r1 on #680).
        ("Cookie: id=a; did=D1d", "Cookie: id=***; did=***"),
        ("{'Cookie': 'id=SEC'}", "{'Cookie': 'id=***'}"),
        ('{"Cookie": "id=SEC; did=D1d"}', '{"Cookie": "id=***; did=***"}'),
        ("Headers({'cookie': 'id=SEC'})", "Headers({'cookie': 'id=***'})"),
        # httpcore's DEBUG header tuples, httpx's repr of a repeated header, escaped JSON, wide
        # spacing, and a credential key other than id (pre-QA on #680's QA round 1 fix).
        (
            "[(b'Set-Cookie', b'id=SEC;path=/')]",
            "[(b'Set-Cookie', b'id=***;path=/')]",
        ),
        (
            "Headers([('cookie','id=SEC'),('cookie','did=D1')])",
            "Headers([('cookie','id=***'),('cookie','did=***')])",
        ),
        ('{\\"cookie\\": \\"id=SEC; did=D1\\"}', '{\\"cookie\\": \\"id=***; did=***\\"}'),
        # A quoted cookie value (RFC 6265), in each form (pre-QA r2 on #514 PR 2).
        ('Cookie: id="SEC"', 'Cookie: id="***"'),
        ('Cookie: id="SEC"; did="D1"', 'Cookie: id="***"; did="***"'),
        ('Set-Cookie: id="S C"; path=/', 'Set-Cookie: id="***"; path=/'),
        ("{'Cookie': 'id=\"SEC\"; did=\"D1\"'}", "{'Cookie': 'id=\"***\"; did=\"***\"'}"),
        ('{"Cookie": "id=\\"SEC\\"; did=D1"}', '{"Cookie": "id=\\"***\\"; did=***"}'),
        (
            '{\\"cookie\\": \\"id=\\\\\\"SEC\\\\\\"; did=D1\\"}',
            '{\\"cookie\\": \\"id=\\\\\\"***\\\\\\"; did=***\\"}',
        ),
        ("[(b'Cookie', b'id=\"SEC\"')]", "[(b'Cookie', b'id=\"***\"')]"),
        ("Cookie:     id=SEC", "Cookie:     id=***"),
        ("Cookie: a=1;   id=SEC", "Cookie: a=1;   id=***"),
        ("Cookie: SynoToken=SEC", "Cookie: SynoToken=***"),
        ("[(b'X-SYNO-Token', b'SEC')]", "[(b'X-SYNO-Token', b'***')]"),
        ('{\\"otp_code\\": 123456}', '{\\"otp_code\\": ***}'),
        ('\\"passwd\\":      \\"SEC\\"', '\\"passwd\\":      \\"***\\"'),
        # A key that only starts like a paging cursor is still a credential.
        ("?next_access_token=SEC", "?next_access_token=***"),
        ('{"next_password": "SEC"}', '{"next_password": "***"}'),
        # A quoted value however long, escaped JSON, wide spacing.
        ('?passwd="' + "a" * 5000 + 'TAIL"', '?passwd="***"'),
        ('{\\"passwd\\":\\"SEC\\"}', '{\\"passwd\\":\\"***\\"}'),
        ('{"passwd":      "SEC"}', '{"passwd":      "***"}'),
        ("X-SYNO-Token:      SEC", "X-SYNO-Token:      ***"),
        # A percent-encoded wrapped link, inside a URL's query too.
        ("thunder://QUFodHRw%2BOi8vdTpDQU5BUlk=", "thunder://***"),
        ("?u=thunder%3A%2F%2FQUFodHRw", "?u=thunder%3A%2F%2F***"),
        ("candid=1", "candid=1"),
        # A placeholder for the user to fill in isn't a secret (`setup`'s client snippet).
        ('"SYNOLOGY_PASSWORD": "<your password>"', '"SYNOLOGY_PASSWORD": "<your password>"'),
        ("?passwd=<your password>", "?passwd=<your password>"),
        # A prefix joined by `-`.
        ("x?access-token=CANARY", "x?access-token=***"),
        ("?x-api-key=CANARY", "?x-api-key=***"),
        # A prefix of several parts (an STS session token in a presigned URL).
        ("?X-Amz-Security-Token=CANARY", "?X-Amz-Security-Token=***"),
        ("?user_refresh_token=CANARY", "?user_refresh_token=***"),
        # A header key with a prefix isn't DSM's header.
        ("my-x-syno-token: v", "my-x-syno-token: v"),
        # A password within the scan's window holding `/`, which the authority fallback can't
        # see past.
        ("https://u:" + "p/" * 50 + "@h/x", "https://***@h/x"),
        ("{'otp_code': 123456, 'x': 1}", "{'otp_code': ***, 'x': 1}"),
        # Quoted `key=value`, a repr of a password holding `'` (double quotes), bytes.
        ('&passwd="CANARY"', '&passwd="***"'),
        (";token='CANARY'", ";token='***'"),
        ('?password="CANARY"&x=1', '?password="***"&x=1'),
        ("""{'passwd': "it's"}""", """{'passwd': "***"}"""),
        ("{'passwd': b'x'}", "{'passwd': b'***'}"),
        # A wrapped link after punctuation that isn't part of a word.
        ("uri:thunder://QUFodHRw", "uri:thunder://***"),
        ("a;thunder://QUFodHRw", "a;thunder://***"),
        ("{thunder://QUFodHRw}", "{thunder://***}"),
        # A wrapped link in a sentence or a Markdown link.
        ("see thunder://QUFodHRw=.", "see thunder://***."),
        ("[link](thunder://QUFodHRw=)", "[link](thunder://***)"),
    ],
)
def test_more_credential_forms(text: str, expected: str) -> None:
    assert redact_secrets(text) == expected


def test_a_url_nested_in_a_query_has_its_own_userinfo_masked() -> None:
    """Each `://` in a match is scanned (pre-QA r6 on #514); `redact_urls` masks the whole
    query value anyway."""
    nested = "https://x/?next=https://u:CANARY@h/x"
    assert redact_secrets(nested) == "https://x/?next=https://***@h/x"
    assert "CANARY" not in redact_urls(nested)


def test_a_nested_url_with_long_userinfo_is_masked() -> None:
    """Past the scan's window, each `://`'s authority is masked to its last `@`, a nested URL's
    too (pre-QA r7 on #514)."""
    nested = "https://x/?next=https://user:eyJ" + "a" * 300 + "CANARY@h/x"
    assert redact_secrets(nested) == "https://x/?next=https://***@h/x"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Bare text in names mode: a name, kept.
        ("download.php?id=7&token=a1b2c3.zip", "download.php?id=7&token=a1b2c3.zip"),
        ("notes;password=old.txt", "notes;password=old.txt"),
        # Inside a URL, masked as ever, userinfo too.
        (
            "https://user:password@domain.example/path?token=SEC&x=1",
            "https://***@domain.example/path?token=***&x=1",
        ),
        ("see https://h/x?passwd=SEC for it", "see https://h/x?passwd=*** for it"),
        # JSON, cookies and headers aren't names: masked either way.
        ('{"passwd": "SEC"}', '{"passwd": "***"}'),
        ("Cookie: id=SEC", "Cookie: id=***"),
        ("X-SYNO-Token: SEC", "X-SYNO-Token: ***"),
        ("ok\nCookie: id=SEC", "ok\nCookie: id=***"),
        ("{'Cookie': 'id=SEC'}", "{'Cookie': 'id=***'}"),
        ("[(b'X-SYNO-Token', b'SEC')]", "[(b'X-SYNO-Token', b'***')]"),
        # A file name that only looks like one, in a listing row (QA round 1 on #681).
        ("📄 Cookie: id=42 recipe.txt", "📄 Cookie: id=42 recipe.txt"),
        ("📄 x-syno-token = notes.txt", "📄 x-syno-token = notes.txt"),
        ('📄 "password": "draft".txt', '📄 "password": "draft".txt'),
        ("📄 'token': 5.txt", "📄 'token': 5.txt"),
        ('📄 "passwd": "a, b".x', '📄 "passwd": "a, b".x'),
        ("'token': 5.txt", "'token': 5.txt"),
        ('"password": "draft".txt', '"password": "draft".txt'),
        ('{\\"token\\": 5.txt}', '{\\"token\\": 5.txt}'),
        # A table's first column, a quoted name, a name after a comma (pre-QA r5 on #681).
        ("  Cookie: id=42 recipe.txt  12 KiB", "  Cookie: id=42 recipe.txt  12 KiB"),
        ("'Cookie: id=42 recipe.txt' not found", "'Cookie: id=42 recipe.txt' not found"),
        ("a.txt, Cookie: id=42.txt", "a.txt, Cookie: id=42.txt"),
        ("  x-syno-token = notes.txt", "  x-syno-token = notes.txt"),
        ("[(b'Cookie', b'id=SEC')]", "[(b'Cookie', b'id=***')]"),
        # Escaped JSON keeps its closing quote (pre-QA r6 on #681).
        ('{\\"passwd\\": \\"SECRET1\\"}', '{\\"passwd\\": \\"***\\"}'),
        ('{\\"passwd\\":\\"S\\",\\"a\\":1}', '{\\"passwd\\":\\"***\\",\\"a\\":1}'),
        ('{\\"X-SYNO-Token\\": \\"S\\"}', '{\\"X-SYNO-Token\\": \\"***\\"}'),
        # A quoted path that ends in the header's name is a path, not a key.
        ("['/share/cookie', 'id=42.txt']", "['/share/cookie', 'id=42.txt']"),
        (
            "Can't copy '/a/fortune cookie' = 'id=3.txt'",
            "Can't copy '/a/fortune cookie' = 'id=3.txt'",
        ),
        ("['/a/x-syno-token', 'notes.txt']", "['/a/x-syno-token', 'notes.txt']"),
        # A quote that isn't a credential's value still ends a URL, so a name after it on the
        # line stays (pre-QA r1 on #809's narrowed fix: the URL ran on past a quoted value).
        (
            "Can't add 'http://h/?ref=' to '/video/a;sid=1.mkv'",
            "Can't add 'http://h/?ref=' to '/video/a;sid=1.mkv'",
        ),
        (
            "Link 'https://h/s/YWJj==' saved as 'dl.php?id=7&token=a1b2c3.zip'",
            "Link 'https://h/s/YWJj==' saved as 'dl.php?id=7&token=a1b2c3.zip'",
        ),
        ('["http://h/?a=", "/video/x;sid=2.mkv"]', '["http://h/?a=", "/video/x;sid=2.mkv"]'),
        ('http://h/?ref="a" to "/v/x;sid=1.txt"', 'http://h/?ref="a" to "/v/x;sid=1.txt"'),
        ('"http://h/a" and "/v/x;sid=1.txt"', '"http://h/a" and "/v/x;sid=1.txt"'),
    ],
)
def test_names_mode_masks_query_items_only_inside_urls(text: str, expected: str) -> None:
    """The model-facing sinks pass ``names=True`` (maintainer, 2026-11-10)."""
    assert redact_secrets(text, names=True) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('http://h/?password="hunter2"', 'http://h/?password="***"'),
        ("http://h/?password='hunter2'", "http://h/?password='***'"),
        # Whatever follows the closing quote.
        ('http://h/?password="hunter2"x', 'http://h/?password="***"x'),
        ('see http://h/x?token="hunter2").', 'see http://h/x?token="***").'),
        ('see http://h/x?token="hunter2"/more', 'see http://h/x?token="***"/more'),
        ('http://h/?password="a"&token="hunter2"', 'http://h/?password="***"&token="***"'),
        # A value opening with `,` or `]`, as a JSON list's separator would.
        ('GET https://nas/x?password=",hunter2"', 'GET https://nas/x?password="***"'),
        ('GET https://nas/x?password="]hunter2"x', 'GET https://nas/x?password="***"x'),
        ("['http://h/?password=',hunter2'']", "['http://h/?password='***'']"),
        # A path parameter and a magnet's passkey.
        ('http://h/a;_sid="hunter2"x', 'http://h/a;_sid="***"x'),
        ('magnet:?xt=urn:btih:a&passkey="hunter2"x', 'magnet:?xt=urn:btih:a&passkey="***"x'),
        # No closing quote: masked to the line's end, as the full pass does.
        ('http://h/?password="hunter2 more', 'http://h/?password="***'),
        ('http://h/?password="hunter2"\nnext line', 'http://h/?password="***"\nnext line'),
        # A JSON or repr credential member right after a URL's `key=`: its key isn't taken as
        # the item's value, so the member's value is still masked.
        ('http://h/?a="password": "hunter2"', 'http://h/?a="password": "***"'),
        ("http://h/?a='passwd': 'hunter2'", "http://h/?a='passwd': '***'"),
        # After a credential key, whose value is masked: the member's value too.
        ('http://h/?token="password": "hunter2"', 'http://h/?token="***": "***"'),
        # Escaped JSON after a URL's `token=` (pre-QA r2 on #809's narrowed fix).
        (
            'http://h/?token=\\"password\\": \\"hunter2\\"}',
            'http://h/?token=***"password\\": \\"***\\"}',
        ),
        # An unclosed value ending in a comma at the line's end (pre-QA r2).
        ('http://h/?password="hunter2,', 'http://h/?password="***'),
        ("http://h/?password='hunter2,", "http://h/?password='***"),
        ('http://h/?password=",', 'http://h/?password="***'),
        ('http://h/?password="hunter2,\nnext', 'http://h/?password="***\nnext'),
        # The URL's own closing quote after an empty credential value (declared, fails closed).
        (
            "Can't add 'http://h/?token=' to '/video/a;sid=1.mkv'",
            "Can't add 'http://h/?token='***'/video/a;sid=***'",
        ),
        ("http://h/?token='passwd': 'hunter2'", "http://h/?token='***': '***'"),
        # A non-credential value stays, and so does a quoted URL in prose or a JSON list.
        ('http://h/?ref="a b"&x=1', 'http://h/?ref="a b"&x=1'),
        ("Can't add 'http://h/?ref=': failed", "Can't add 'http://h/?ref=': failed"),
        ('["http://h/?a=","https://h2/?b=1"]', '["http://h/?a=","https://h2/?b=1"]'),
        ('a "http://h/?q=1" b', 'a "http://h/?q=1" b'),
        # A credential key with an empty value just before a quote: what follows, up to the next
        # quote, is read as its value, as the full pass reads it (it fails closed).
        ("Can't add 'http://h/?token=': failed", "Can't add 'http://h/?token='***"),
        ('["http://h/?token=","https://h2/x"]', '["http://h/?token="***"https://h2/x"]'),
    ],
)
def test_names_mode_masks_a_quoted_credential_in_a_url(text: str, expected: str) -> None:
    """A quoted query value ended the URL match, so names mode showed `?password="…"` (#809).
    Inside a URL, names mode now reads a credential's value as the full pass does."""
    assert redact_secrets(text, names=True) == expected
    assert redact_secrets(text) == expected


def test_a_bare_member_value_is_masked_after_the_header_pass() -> None:
    """The member pass before the URL pass takes quoted values only: a number masked there would
    change what the header pass reads, and a cookie glued to the header was then shown (pre-QA r1
    on #809's narrowed fix)."""
    out = redact_secrets('"otp_code": 1X-SYNO-Token: aCookie: id=SECRET')
    assert "SECRET" not in out, out
    assert out == '"otp_code": ***X-SYNO-Token: aCookie: id=***'
    # And as escaped JSON (pre-QA r2).
    out = redact_secrets('\\"otp_code\\": 1X-SYNO-Token: aCookie: id=SECRET')
    assert "SECRET" not in out, out


# #823: quoted credential values the patterns ended too soon. Each row's secret is `SEKRET`.
_QUOTED_SHAPES = [
    pytest.param('["http://h/?password=\\"sec SEKRET\\""]', id="json-escaped-quotes"),
    pytest.param('Cookie: id=1 http://h/?api_key="x;passwd=\\"SEKRET\\""', id="escaped-inside"),
    pytest.param('Cookie: id="sec;SEKRET"', id="cookie-quoted-semicolon"),
    pytest.param('{"Cookie": "id=\\"a;SEKRET\\""}', id="cookie-json-semicolon"),
    pytest.param("http://h/?password=“sec SEKRET” x", id="curly-double"),
    pytest.param("http://h/?password=‘sec SEKRET’ x", id="curly-single"),
    pytest.param("http://h/?password=`sec SEKRET` x", id="backtick"),
]


@pytest.mark.parametrize("text", _QUOTED_SHAPES)
@pytest.mark.parametrize("names", [False, True], ids=["full", "names"])
def test_a_quoted_credential_is_masked_to_its_closing_quote(text: str, names: bool) -> None:
    out = redact_secrets(text, names=names)
    assert "SEKRET" not in out, out


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('Cookie: id="sec;ret"', 'Cookie: id="***"'),
        ("http://h/?password=“sec ret” x", "http://h/?password=*** x"),
        ('["http://h/?password=\\"sec ret\\""]', '["http://h/?password=***"***\\""]'),
    ],
)
def test_a_quoted_credential_keeps_what_follows(text: str, expected: str) -> None:
    assert redact_secrets(text, names=True) == expected


@pytest.mark.parametrize(
    "text",
    [
        # Outside a URL a name keeps its quotes, curly or not (maintainer, 2026-11-10).
        "my password=“sec ret”.txt",
        "notes ?token=`a b`.md",
        # Not a credential key.
        "http://h/?ref=“a b” x",
        'Tom & Jerry "the movie"',
    ],
)
def test_names_mode_keeps_quoted_names(text: str) -> None:
    assert redact_secrets(text, names=True) == text


@pytest.mark.parametrize(
    "text",
    [
        "Error 408 on '/music/Rock&sid=`Live`.mp3': no such file",
        "Folder /photos/Trip ?pwd=“Paris” 2024 is locked",
        'Upload failed: /video/clip?token="final cut".mkv',
        "my password=“sec ret”.txt",
    ],
)
def test_an_error_keeps_quoted_names_outside_a_url(text: str) -> None:
    """An error's text goes through `redact_urls`, then the reply's names pass: a quoted
    ``key=`` value outside a URL is a name there too (QA r1 on #912)."""
    assert redact_secrets(redact_urls(text), names=True) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Saved \u201chttp://h/dl?token=\u201d to \u201c/video/report.pdf\u201d ok",
            "Saved \u201chttp://h/dl?token=*** to \u201c/video/report.pdf\u201d ok",
        ),
        (
            "Use `http://h/?token=` and `report.pdf` here",
            "Use `http://h/?token=*** and `report.pdf` here",
        ),
        (
            "Saved \u2018http://h/dl?sid=\u2019 then \u2018/video/a b.mkv\u2019",
            "Saved \u2018http://h/dl?sid=*** then \u2018/video/a b.mkv\u2019",
        ),
        # Followed by sentence punctuation and a space (QA r1 on #912).
        (
            "See `http://h/?token=`. Then `/video/a.mkv` failed with 408",
            "See `http://h/?token=*** Then `/video/a.mkv` failed with 408",
        ),
        (
            "URL \u201chttp://h/?sid=\u201d: \u201c/v/My Movie.mkv\u201d not found",
            "URL \u201chttp://h/?sid=*** \u201c/v/My Movie.mkv\u201d not found",
        ),
        # A JSON-escaped quote (pre-QA r4 on #823).
        (
            '{"m": "see \\"http://h/?token=\\" to \\"/a.pdf\\""}',
            '{"m": "see \\"http://h/?token=***" to \\"/a.pdf\\""}',
        ),
        # Followed by a comma or a bracket (pre-QA r3 on #823).
        (
            "Link: `http://h/?token=`, then `/v/a.mkv` ok",
            "Link: `http://h/?token=***, then `/v/a.mkv` ok",
        ),
        (
            "(\u201chttp://h/?sid=\u201d) and \u201c/v/a.mkv\u201d",
            "(\u201chttp://h/?sid=*** and \u201c/v/a.mkv\u201d",
        ),
    ],
)
def test_a_quote_closing_an_empty_value_keeps_what_follows(text: str, expected: str) -> None:
    """A URL in curly quotes or backticks ending with an empty credential: its closing quote
    isn't read as opening a value, so the path after it stays (pre-QA r1 on #823)."""
    assert redact_secrets(text, names=True) == expected
    assert redact_urls(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            'See "http://h/?token=". Then "/video/a b.mkv" failed',
            'See "http://h/?token=***". Then "/video/a b.mkv" failed',
        ),
        (
            "See 'http://h/?token='; then '/video/a b.mkv' failed",
            "See 'http://h/?token=***'; then '/video/a b.mkv' failed",
        ),
        (
            'URL "http://h/?sid=": "/v/a b.mkv" gone',
            'URL "http://h/?sid=***": "/v/a b.mkv" gone',
        ),
    ],
)
def test_a_straight_quote_closing_an_empty_value_keeps_what_follows(
    text: str, expected: str
) -> None:
    """`redact_urls`' gate (`_QUOTED_CREDENTIAL`): a straight quote then `.`, `;` or `:` and a
    space closes the URL, so its added reading isn't used (pre-QA r5 on #912)."""
    assert redact_urls(text) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            'See "http://h/?token=". Then "/video/a b.mkv" failed, retry http://x/?sid=`abc`',
            'See "http://h/?token=***". Then "/video/a b.mkv" failed, retry http://x/?sid=***',
        ),
        (
            "See 'http://h/?token='; then '/video/a b.mkv' failed, retry http://x/?sid=\"abc\"x",
            "See 'http://h/?token=***'; then '/video/a b.mkv' failed, retry http://x/?sid=***",
        ),
        (
            'URL "http://h/?sid=": "/v/a b.mkv" gone, http://x/?token=\u201cq r\u201d',
            'URL "http://h/?sid=***": "/v/a b.mkv" gone, http://x/?token=***',
        ),
        # Each pins one of the added URL pattern's opener checks, or its use for the spans
        # (pre-QA r6 on #912).
        (
            "See 'http://h/?token='. Then '/video/a b.mkv' failed, retry http://x/?sid=`abc`",
            "See 'http://h/?token=***'. Then '/video/a b.mkv' failed, retry http://x/?sid=***",
        ),
        (
            'See http://h/?token=". Path /v/a b.mkv\nthen http://x/?sid=`abc`',
            'See http://h/?token=***". Path /v/a b.mkv\nthen http://x/?sid=***',
        ),
        (
            "See http://h/?token='. Path /v/a b.mkv\nthen http://x/?sid=`abc`",
            "See http://h/?token=***'. Path /v/a b.mkv\nthen http://x/?sid=***",
        ),
        (
            'See "http://h/?token=". Then "/v/clip?password=`final cut`.mkv" failed, '
            "retry http://x/?sid=`abc`",
            'See "http://h/?token=***". Then "/v/clip?password=`final cut`.mkv" failed, '
            "retry http://x/?sid=***",
        ),
    ],
)
def test_an_empty_value_keeps_what_follows_beside_another_quoted_credential(
    error: str, expected: str
) -> None:
    """Another quoted credential in the text opens `redact_urls`' added reading, whose URL
    pattern follows the same opener rule (QA r2 on #912: it read `". Then "` as the value)."""
    prefix = "Error executing tool x: "
    assert redact_secrets(prefix + redact_urls(error), names=True) == prefix + expected


@pytest.mark.parametrize(
    "text",
    [
        'Couldn\'t create task for http://h/f?a=b;sid="SECRET"x',
        repr(ValueError('bad uri http://h/f?a=b;sid="SECRET"x')),
    ],
)
def test_an_apostrophe_in_the_text_keeps_the_added_reading(text: str) -> None:
    """`repr` writes the text in `"…"` once the added reading masks its only `"`, and in
    `'…'` while the base reading keeps it: its escaped quotes are compared as plain ones, so
    every `'` doesn't read as new text and drop #823's reading (pre-QA r6 on #912; Download
    Station's errors are `redact_urls(repr(e))`)."""
    assert "SECRET" not in redact_secrets(redact_urls(text), names=True)


def test_a_titles_quote_then_punctuation_opens_no_value() -> None:
    """`_EXTRA_TITLE_ITEM`'s `'` opener: an empty value's closing quote then `. ` keeps the
    quoted name after it (pre-QA r5 on #912)."""
    assert (
        redact_title("f.bin?token='. Then 'My Movie' 2024")
        == "f.bin?token=*** Then 'My Movie' 2024"
    )


@pytest.mark.parametrize(
    "text",
    [
        'https://h/?sid="x"&token=\u201csec ret\u201d',
        'see https://h/?sid="x";password=\\"sec ret\\" now',
        'http://h/?a=1&sid="x"&password=`sec ret`',
    ],
)
def test_names_mode_masks_a_quoted_value_after_an_earlier_quoted_one(text: str) -> None:
    """Names mode reads a URL holding a quoted value whole (#809's pattern), so #823's shapes
    after one are inside it too (pre-QA r5 on #912: `_URL_IN_TEXT` ended the URL at the first
    quote)."""
    assert "sec" not in redact_secrets(text, names=True)
    assert "ret" not in redact_secrets(redact_urls(text), names=True)


def test_a_json_list_item_ending_with_an_empty_credential_keeps_the_next_item() -> None:
    """``redact_urls`` (an error's reply) keeps the item after a URL ending in ``sid=``: the
    quote closing it isn't read as opening the value (pre-QA r3 on #823)."""
    assert redact_urls('["http://h/?sid=", "/v/a.mkv"]') == '["http://h/?sid=***", "/v/a.mkv"]'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('http://h/?a=b;sid="SEKRET"x', "http://h/?a=***"),
        ('http://h/x;sid=&password="SEKRET"x', "http://h/x;sid=***"),
        ("http://h/?password=“sec SEKRET” x", "http://h/?password=*** x"),
    ],
)
def test_redact_urls_reads_a_credentials_quoted_value(text: str, expected: str) -> None:
    """#823: the scan ended a URL at the quote, and the value after it was shown."""
    assert redact_urls(text) == expected


@pytest.mark.parametrize(
    ("title", "url_derived", "expected"),
    [
        ('f.bin?token="ab SEKRET"', True, "f.bin?token=***"),
        ('file.bin?password="a SEKRET"', False, "file.bin?password=***"),
        ("f.bin?token='ab SEKRET'", True, "f.bin?token=***"),
        ("file.bin?q='a SEKRET'", False, "file.bin?q=***"),
        ("file.bin?q=“a SEKRET”", False, "file.bin?q=***"),
        # An empty value's closing quote, followed by a space, opens nothing (pre-QA r4).
        ("f.bin?q=' then 'x y' z", False, "f.bin?q=*** then 'x y' z"),
    ],
)
def test_redact_title_masks_a_quoted_value_to_its_quote(
    title: str, url_derived: bool, expected: str
) -> None:
    """#823: `_QUERY_ITEM` stopped at the first space, and the rest of the value was shown."""
    assert redact_title(title, url_derived=url_derived) == expected


def _title_before_823(title: str, *, url_derived: bool = False) -> str:
    """`redact_title` as it read before #823's added reading."""
    from mcp_synology.core import redaction as r

    title = r._QUERY_ITEM.sub(lambda m: f"{m.group(1)}{m.group(2)}=***", r._redact_urls(title))
    if url_derived:
        title = r._TOKEN_RUN.sub(lambda m: "***" if r._is_token(m.group(0)) else m.group(0), title)
    return title


def _uri_before_823(uri: str) -> str:
    """`redact_uri` as it read before #823."""
    from mcp_synology.core import redaction as r

    return r._redact_quoted_url(r._redact_secrets(r._redact_urls(uri), names=True))


def _tracker_before_823(url: str) -> str:
    """`redact_tracker` as it read before #823, with the reply's names pass."""
    from mcp_synology.core import redaction as r

    parsed = r._redact_secrets(r.redact_url(url), names=True)
    if parsed == r._redact_secrets(_uri_before_823(url), names=True):
        return r._redact_secrets(parsed, names=True)
    return r._redact_secrets(r._scheme_only(url), names=True)


def _uri_list_before_823(value: str) -> str:
    """`redact_uri_list` as it read before #823."""
    import json

    from mcp_synology.core import redaction as r

    try:
        parsed = json.loads(value)
    except (ValueError, RecursionError):
        parsed = None
    is_list = isinstance(parsed, list) and all(isinstance(u, str) for u in parsed)
    scanned = r._redact_urls(value)
    words = r._words(value, json_text=is_list)
    hidden = (words - r._words(r._redact_secrets(scanned), json_text=is_list)) | (
        words - r._words(r._redact_secrets(repr(scanned)), json_text=is_list)
    )

    def one(uri: str) -> str:
        try:
            shown = r._redact_quoted_url(r._redact_secrets(r._redact_urls(uri)))
        except UnicodeError:
            return r._scheme_only(uri)
        return r._scheme_only(uri) if hidden & r._words(shown) else shown

    if is_list:
        assert isinstance(parsed, list)
        return json.dumps([one(u) for u in parsed])
    return ",".join(one(piece) for piece in r._UNESCAPED_COMMA.split(value))


def test_a_tracker_whose_readings_differed_is_still_shown_as_its_scheme() -> None:
    """With #823's readings, `redact_uri` and the parse agreed on a URL whose readings differed
    before, so its text showed (pre-QA r1 on #823): the check compares the earlier readings."""
    url = 'http://h/x.torrent_sid=`&Q5061Z`#?a=\u2018Q5063ZQ5066Zabab#?x_token="Q5072ZQ5073Z"x'
    assert redact_secrets(redact_tracker(url), names=True) == "http://***"


def _added_reading_pairs() -> list[tuple[Callable[[str], str], Callable[[str], str]]]:
    """Each function with #823's readings, and as it read before, with the passes after it."""
    from mcp_synology.core import redaction as r

    return [
        (r.redact_secrets, r._redact_secrets),
        (partial(r.redact_secrets, names=True), partial(r._redact_secrets, names=True)),
        (
            lambda t: r.redact_secrets(repr(r.redact_urls(t))),
            lambda t: r._redact_secrets(repr(r._redact_urls(t))),
        ),
        (
            lambda t: r.redact_secrets(r.redact_title(t), names=True),
            lambda t: r._redact_secrets(_title_before_823(t), names=True),
        ),
        (
            lambda t: r.redact_secrets(r.redact_title(t, url_derived=True), names=True),
            lambda t: r._redact_secrets(_title_before_823(t, url_derived=True), names=True),
        ),
        (
            lambda t: r.redact_secrets(r.redact_uri(t), names=True),
            lambda t: r._redact_secrets(_uri_before_823(t), names=True),
        ),
        (
            lambda t: r.redact_secrets(r.redact_tracker(t), names=True),
            lambda t: _tracker_before_823(t),
        ),
        # A result redacted again: Surveillance Station's `_masked_query`, then the reply's
        # pass; a log record of a reply (pre-QA r2).
        (
            lambda t: r.redact_secrets(r.redact_secrets(t, names=True), names=True),
            lambda t: r._redact_secrets(r._redact_secrets(t, names=True), names=True),
        ),
        (
            lambda t: r.redact_secrets(r.redact_secrets(t, names=True)),
            lambda t: r._redact_secrets(r._redact_secrets(t, names=True)),
        ),
        (
            lambda t: r.redact_secrets(r.redact_secrets(t)),
            lambda t: r._redact_secrets(r._redact_secrets(t)),
        ),
        (r.redact_uri_list, _uri_list_before_823),
        # An error's reply: `redact_urls` over the error text, then the reply's pass, alone
        # and after the reply's prefix (QA r1 on #912).
        (
            lambda t: r.redact_secrets(r.redact_urls(t), names=True),
            lambda t: r._redact_secrets(r._redact_urls(t), names=True),
        ),
        (
            lambda t: r.redact_secrets(f"Error: {r.redact_urls(t)}", names=True),
            lambda t: r._redact_secrets(f"Error: {r._redact_urls(t)}", names=True),
        ),
    ]


# Inputs the fuzz below found when a check was removed (pre-QA r2 on #823), with the pair of
# `_added_reading_pairs` each leaked through.
_LEAKED_UNDER_A_MUTANT = [
    pytest.param(
        2,
        "http://h/p;api_key=\"Q38675Z;q=`:/`?password='\x01Q38679ZQ38680Z\nCookie: "
        'id="\ufeffQ38691Z";sid=`Q38692Z`\nCookie: sid="\r\n";sid=\'\x01=',
        id="a-repr-escape-splits-a-run",
    ),
    pytest.param(
        8,
        "{'Cookie': 'id=Q31932ZQ31933Z#'}\nhttp://h/p#?token=`x yQ31936Z\u200b`?token="
        "'Q31938Z\u200b'\nhttp://h/p#?sid=`\\Q31948Z\u200b`&sid=?\u200b?Q31953Z",
        id="a-second-pass",
    ),
    pytest.param(
        10,
        'Cookie: sid=`\ufeff;=`;sid=\'?Q2032Z\x01\nCookie: id=\\"Q2037Z,Q2039ZQ2040Z\\";'
        "sid=`Q2041ZQ2042Z Q2044Z`",
        id="a-uri-list",
    ),
    pytest.param(
        11,
        "f.bin&amp;password=\u00ab'http://h/&quot;\u00bb?password=`Q80972Z`&_sid='\\Q80974Z, "
        "{'Cookie': 'passkey=\\\"Q81020ZQ81021Z'\\\"'}",
        id="urls-then-the-reply-pass",
    ),
    pytest.param(
        3,
        "user Q48760Z: Cookie: sid=Q48740Z;sid='Q48741Z {'Cookie': 'id==Q48760Z\n'} Cookie: "
        "api_key=\u200b;sid=\u201cQ48729Z\r\n\u200bQ48732Z\u201d user Q48758Z:",
        id="a-value-equal-to-a-word-elsewhere",
    ),
]


@pytest.mark.parametrize(("pair", "text"), _LEAKED_UNDER_A_MUTANT)
def test_inputs_that_leaked_under_a_mutant_show_nothing_more(pair: int, text: str) -> None:
    new, old = _added_reading_pairs()[pair]
    found = re.compile(r"Q\d+Z")
    assert not set(found.findall(new(text))) - set(found.findall(old(text)))


def test_the_added_readings_never_show_what_the_patterns_mask() -> None:
    """#823's readings are kept only where they show nothing the patterns alone hide: a
    seeded fuzz of quoted credential shapes, each function and its reply and log passes."""
    import random

    rng = random.Random(823)
    keys = ["password", "token", "sid", "id", "q", "api_key", "page_token"]
    quotes = [('"', '"'), ("'", "'"), ('\\"', '\\"'), ("“", "”"), ("`", "`"), ("", "")]
    # A character `repr` escapes (a control, an invisible) or a CRLF too (pre-QA r2).
    fill = [" ", ";", "&", "=", "#", "?", ",", "x", "/", ":", "\\", "\n", "x y", "\x01", "\u200b"]
    fill += ["\r\n", "\ufeff"]
    n = [0]

    def secret() -> str:
        n[0] += 1
        return f"Q{n[0]}Z"

    def value() -> str:
        o, c = rng.choice(quotes)
        body = "".join(rng.choice([secret(), rng.choice(fill)]) for _ in range(rng.randint(1, 4)))
        return o + body + (c if rng.random() < 0.8 else "")

    def word() -> str:
        # A secret's own text as a plain word elsewhere (a password equal to the account's
        # name: QA r1 on #912), counted below.
        return f"user Q{rng.randint(max(1, n[0] - 3), n[0] + 3)}Z:"

    def piece() -> str:
        items = "".join(
            f"{rng.choice(['?', '&', ';', '#?'])}{rng.choice(keys)}={value()}"
            for _ in range(rng.randint(1, 3))
        )
        return rng.choice(
            [
                f"http://h/p{items}",
                f"Cookie: {rng.choice(keys)}={value()};sid={value()}",
                f"{{'Cookie': '{rng.choice(keys)}={value()}'}}",
                f"f.bin{items}",
            ]
        )

    pairs = _added_reading_pairs()
    found = re.compile(r"Q\d+Z")
    for _ in range(1500):
        parts = [piece() for _ in range(rng.randint(1, 3))]
        parts += [word() for _ in range(rng.randint(0, 2))]
        rng.shuffle(parts)
        text = rng.choice([" ", "\n"]).join(parts)
        for new, old in pairs:
            shown, before = Counter(found.findall(new(text))), Counter(found.findall(old(text)))
            assert not shown - before, text


@pytest.mark.parametrize(
    ("error", "expected_end"),
    [
        # A password equal to a word shown elsewhere (QA r1 on #912).
        ("user admin: /a&passwd=\u2019x http://h/&\u2019&passwd=admin", "&passwd=***"),
        # A cookie that reads as a header only at the start of the text.
        ("Cookie: x;sid=\u2018'token': \"\u2019SECRETx", "'token': \"***"),
    ],
)
def test_an_error_reply_shows_nothing_main_masks(error: str, expected_end: str) -> None:
    """A tool's error goes through `redact_urls`, after a prefix, then the reply's names pass:
    QA r1 on #912 found each of these showing a credential the patterns alone mask."""
    from mcp_synology.core import redaction as r

    def reply(scan: Callable[[str], str], names: Callable[[str], str]) -> str:
        return names(f"Error executing tool x: {scan(error)}")

    shown = reply(redact_urls, partial(redact_secrets, names=True))
    assert shown.endswith(expected_end)
    assert shown == reply(r._redact_urls, partial(r._redact_secrets, names=True))


@pytest.mark.parametrize(
    ("text", "based", "masked"),
    [
        # Beside its key where the base reading masks it; the word shows elsewhere too.
        ("user admin pw=admin", "user admin pw=***", "user *** pw=admin"),
        # More often than the base reading shows it.
        ("admin admin", "admin ***", "admin*admin"),
        # Beside the run before it with the text between them as in the original.
        ("a/b", "a b", "a/b"),
    ],
    ids=["beside-its-key", "more-often", "same-text-between"],
)
def test_a_value_equal_to_a_word_shown_elsewhere_counts_as_shown(
    text: str, based: str, masked: str
) -> None:
    """QA r1 on #912: compared as a set of runs, a credential value equal to a word shown
    elsewhere (a password equal to the account's name) read as already shown."""
    from mcp_synology.core import redaction as r

    assert r._more_masked(text, lambda _: based, lambda _: masked) == based


def test_a_lone_surrogate_in_a_magnets_tracker_raises_nothing() -> None:
    """With #823's scan the magnet's match takes in its `tr=` URL, whose quoting can't encode
    a lone surrogate (QA r1 on #912): the URL is masked instead."""
    magnet = 'magnet:?passkey="x"&tr=http://h/\ud800?k=1'
    assert redact_urls(magnet) == "magnet:?passkey=***&tr=***"
    assert redact_uri(magnet) == "magnet:?passkey=***&tr=***"
    assert redact_uri_list(magnet) == "magnet:?***"
    assert redact_url("magnet:?tr=http://h/\ud800?k=1") == "magnet:?tr=***"


def test_a_uri_whose_readings_each_show_more_is_shown_as_its_scheme() -> None:
    """Where #823's reading and the earlier one each show something the other hides,
    `redact_uri` shows the scheme alone (pre-QA r2 on #823)."""
    uri = 'ftp://h:5001#?token="Q1Z#?user_password=\\"Q2Z\\"?passkey=„Q3ZQ4Z&amp;Q5Z“'
    assert redact_uri(uri) == "ftp://***"


def test_past_its_budget_the_base_reading_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """The added reading shows a run the base reading doesn't, unrelated to any it hides, so
    it's kept; once the substring check's budget is spent, the base reading is (pre-QA r2)."""
    from mcp_synology.core import redaction as r

    def base(text: str) -> str:
        return "*** shown"

    def more(text: str) -> str:
        return "*** ***w"

    assert r._more_masked("hidden shown", base, more) == "*** ***w"
    monkeypatch.setattr(r, "_MORE_MASKED_BUDGET", 0)
    assert r._more_masked("hidden shown", base, more) == "*** shown"


def test_past_the_length_the_patterns_reading_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """A text longer than `_MORE_MASKED_MAX_TEXT` gets the reading each function gave before
    #823, at its cost (pre-QA r2 on #823: the added readings doubled a pass)."""
    from mcp_synology.core import redaction as r

    text = 'see http://h/?a=1&token=\\"Q1Z Q2Z\\" and Cookie: sid="Q3Z;Q4Z" done'
    uri = "http://h/p?a=1&token=`Q1Z&Q2Z`&b=2"
    assert r.redact_secrets(text) != r._redact_secrets(text)
    assert r.redact_urls(text) != r._redact_urls(text)
    assert r.redact_uri(uri) != _uri_before_823(uri)
    monkeypatch.setattr(r, "_MORE_MASKED_MAX_TEXT", 10)
    assert r.redact_secrets(text) == r._redact_secrets(text)
    assert r.redact_secrets(text, names=True) == r._redact_secrets(text, names=True)
    assert r.redact_urls(text) == r._redact_urls(text)
    assert r.redact_uri(uri) == _uri_before_823(uri)
