"""Tests for ref parsing and formatting."""

from __future__ import annotations

import sys

import pytest

from agent_discogs.refs import (
    LOOKUPS,
    PREFIX_TO_TYPE,
    RefError,
    RefProblem,
    Target,
    make_ref,
    parse_ref,
    resolve,
)


class TestMakeRef:
    def test_artist(self) -> None:
        assert make_ref("artist", 3857) == "@a3857"

    def test_release(self) -> None:
        assert make_ref("release", 367113) == "@r367113"

    def test_master(self) -> None:
        assert make_ref("master", 4917) == "@m4917"

    def test_label(self) -> None:
        assert make_ref("label", 281) == "@l281"


class TestParseRef:
    def test_artist_ref(self) -> None:
        assert parse_ref("@a3857") == ("artist", 3857)

    def test_release_ref(self) -> None:
        assert parse_ref("@r367113") == ("release", 367113)

    def test_master_ref(self) -> None:
        assert parse_ref("@m4917") == ("master", 4917)

    def test_label_ref(self) -> None:
        assert parse_ref("@l281") == ("label", 281)

    def test_raw_id(self) -> None:
        assert parse_ref("367113") == ("unknown", 367113)

    def test_invalid_no_at(self) -> None:
        with pytest.raises(ValueError, match="Invalid ref format"):
            parse_ref("badref")

    def test_invalid_prefix(self) -> None:
        with pytest.raises(ValueError, match="Invalid ref prefix"):
            parse_ref("@x123")

    def test_invalid_non_numeric(self) -> None:
        with pytest.raises(ValueError, match="Invalid ref"):
            parse_ref("@abc")

    @pytest.mark.parametrize(
        ("ref", "message"),
        [
            ("@r²", "Invalid ref @r²"),
            ("²", "Invalid ref format"),
            ("@a¹2", "Invalid ref @a¹2"),
        ],
    )
    def test_invalid_non_decimal_digits(self, ref: str, message: str) -> None:
        # str.isdigit() accepts these, but int() rejects them.
        with pytest.raises(ValueError, match=message):
            parse_ref(ref)


class TestResolve:
    """Which entity a ref names for a lookup; `test_cli_refs.py` covers what the
    CLI advises about one it does not take."""

    @pytest.mark.parametrize("lookup", [name for name in LOOKUPS if name != "list"])
    def test_what_each_lookup_takes(self, lookup: str) -> None:
        accepted = LOOKUPS[lookup]
        assert resolve("12", lookup) == Target("12", accepted[0], 12)
        for kind in PREFIX_TO_TYPE.values():
            ref = make_ref(kind, 12)
            if kind in accepted:
                assert resolve(ref, lookup) == Target(ref, kind, 12)
                continue
            with pytest.raises(RefError) as raised:
                resolve(ref, lookup)
            assert raised.value.problem == RefProblem(ref, lookup, found=(kind, 12))

    @pytest.mark.parametrize(
        ("lookup", "found"), [("master", None), ("artist", ("master", 12))]
    )
    def test_a_ref_without_its_at_is_never_read(
        self, lookup: str, found: tuple[str, int] | None
    ) -> None:
        with pytest.raises(RefError) as raised:
            resolve("m12", lookup)
        assert raised.value.problem == RefProblem("m12", lookup, True, found)

    def test_a_ref_without_its_at_and_too_long_to_read(self) -> None:
        ref = "r" + "1" * 5000
        limit = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(4300)  # Python's default
        try:
            with pytest.raises(ValueError, match=r"^r1+ is missing the @ of a ref, "):
                resolve(ref, "release")
        finally:
            sys.set_int_max_str_digits(limit)

    def test_a_list_id_is_no_typed_ref(self) -> None:
        assert resolve("12", "list") == Target("12", "list", 12)
        for ref in ("@r12", "r12", "²"):
            with pytest.raises(RefError, match="no list id") as raised:
                resolve(ref, "list")
            assert raised.value.problem == RefProblem(ref, "list")


class TestRoundTrip:
    def test_roundtrip(self) -> None:
        for entity_type in ("artist", "release", "master", "label"):
            ref = make_ref(entity_type, 12345)
            parsed_type, parsed_id = parse_ref(ref)
            assert parsed_type == entity_type
            assert parsed_id == 12345
