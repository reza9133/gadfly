"""The client-side helpers that publishers and reporters rely on."""

import hashlib

import pytest

from scripts import gadfly_tools as tools
from tests.direct.support import BRIEF, BRIEF_HASH, Q_DVD, Q_FINES


def test_sha256_hex_is_prefixed_lowercase_and_matches_hashlib():
    assert tools.sha256_hex(b"abc") == "0x" + hashlib.sha256(b"abc").hexdigest()
    assert tools.sha256_hex(b"") == "0xe3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert BRIEF_HASH == tools.sha256_hex(BRIEF)


def test_new_salt_is_unique_and_acceptable_to_the_contract():
    salts = {tools.new_salt() for _ in range(50)}
    assert len(salts) == 50
    assert all(tools.SALT_PATTERN.fullmatch(s) and len(s) == 43 for s in salts)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("  a   b\t\nc  ", "a b c"),
        ("zero\u200bwidth\u2060joiner", "zerowidthjoiner"),
        ("bidi\u202etrick\u2066", "biditrick"),
        ("bell\x07and\x1bescape", "bell and escape"),
        ("non\u00a0breaking", "non breaking"),
        ("", ""),
        ("already clean", "already clean"),
        ("\ufefftrailing bom", "trailing bom"),
    ],
)
def test_squash_normal_form(raw, expected):
    assert tools.squash(raw) == expected


def test_quote_in_brief_uses_the_contract_rule():
    assert tools.quote_in_brief(Q_FINES, BRIEF)
    assert tools.quote_in_brief("  " + Q_DVD.replace(" ", "   ") + "\n", BRIEF.decode())
    assert tools.quote_in_brief("1.1 A standard book may be borrowed for 21 days. 1.2 A DVD", BRIEF)
    assert not tools.quote_in_brief(Q_DVD.lower(), BRIEF)
    assert not tools.quote_in_brief("A DVD may be borrowed for 8 days.", BRIEF)


def test_commitment_depends_on_every_field():
    base = dict(publisher_address="0x" + "ab" * 20, bounty_id="B-1", reporter_address="0x" + "cd" * 20,
                ordinal=0, quote=Q_FINES, claim="A claim that is long enough to pass.", salt="s" * 20)
    value = tools.commitment(**base)
    assert value.startswith("0x") and len(value) == 66
    for field, other in [("publisher_address", "0x" + "ee" * 20), ("bounty_id", "B-2"),
                         ("reporter_address", "0x" + "ee" * 20), ("ordinal", 1), ("quote", Q_DVD),
                         ("claim", "Another claim that is long enough."), ("salt", "t" * 20)]:
        assert tools.commitment(**{**base, field: other}) != value, field


def test_commitment_is_case_insensitive_for_addresses_and_normalises_text():
    a = tools.commitment("0xABCDEF" + "0" * 34, "B-1", "0x" + "CD" * 20, 0, "  " + Q_FINES + " ",
                         "A   claim\nthat is long enough to pass.", "s" * 20)
    b = tools.commitment("0xabcdef" + "0" * 34, "B-1", "0x" + "cd" * 20, 0, Q_FINES,
                         "A claim that is long enough to pass.", "s" * 20)
    assert a == b


def test_length_prefixing_prevents_field_boundary_shifts():
    kwargs = dict(publisher_address="0x" + "ab" * 20, bounty_id="B-1",
                  reporter_address="0x" + "cd" * 20, ordinal=0, salt="s" * 20)
    one = tools.commitment(quote="x" * 20 + "yy", claim="z" * 30, **kwargs)
    two = tools.commitment(quote="x" * 20, claim="yy" + "z" * 30, **kwargs)
    assert one != two


@pytest.mark.parametrize(
    "overrides",
    [
        {"salt": "short"},
        {"salt": "bad salt with spaces!!"},
        {"ordinal": -1},
        {"quote": "tiny"},
        {"quote": "q" * 281},
        {"claim": "tiny claim"},
        {"claim": "c" * 701},
    ],
)
def test_commitment_refuses_values_the_contract_would_refuse(overrides):
    kwargs = dict(publisher_address="0x" + "ab" * 20, bounty_id="B-1",
                  reporter_address="0x" + "cd" * 20, ordinal=0, quote=Q_FINES,
                  claim="A claim that is long enough to pass.", salt="s" * 20)
    kwargs.update(overrides)
    with pytest.raises(ValueError):
        tools.commitment(**kwargs)


def test_fence_tag_is_deterministic_and_sixteen_hex_characters():
    tag = tools.fence_tag(BRIEF_HASH, "0x" + "11" * 32)
    assert tag == tools.fence_tag(BRIEF_HASH, "0x" + "11" * 32)
    assert tag != tools.fence_tag(BRIEF_HASH, "0x" + "22" * 32)
    assert tag != tools.fence_tag("0x" + "00" * 32, "0x" + "11" * 32)
    assert len(tag) == 16 and int(tag, 16) >= 0


def test_cli_hash_check_quote_and_commit(tmp_path, capsys):
    brief = tmp_path / "brief.md"
    brief.write_bytes(BRIEF)
    assert tools._main(["hash", str(brief)]) == 0
    out = capsys.readouterr().out
    assert f"sha256={BRIEF_HASH}" in out and f"bytes={len(BRIEF)}" in out
    assert tools._main(["check-quote", str(brief), "--quote", Q_DVD]) == 0
    assert "found" in capsys.readouterr().out
    assert tools._main(["check-quote", str(brief), "--quote", "nowhere to be found"]) == 1
    assert "NOT FOUND" in capsys.readouterr().out
    argv = ["commit", "--publisher", "0x" + "ab" * 20, "--bounty-id", "B-1", "--reporter",
            "0x" + "cd" * 20, "--ordinal", "2", "--quote", Q_FINES, "--claim",
            "A claim that is long enough to pass.", "--salt", "s" * 20]
    assert tools._main(argv) == 0
    out = capsys.readouterr().out
    expected = tools.commitment("0x" + "ab" * 20, "B-1", "0x" + "cd" * 20, 2, Q_FINES,
                                "A claim that is long enough to pass.", "s" * 20)
    assert f"commitment={expected}" in out
