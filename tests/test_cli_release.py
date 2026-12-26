"""`get release` in each output format, made from the one result
`releases.read_release()` returns to any caller."""

from __future__ import annotations

import json
from typing import Any

import pytest
from click.testing import CliRunner

from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.formatting import format_release
from agent_discogs.json_output import full_dump
from agent_discogs.projections import project_release
from agent_discogs.releases import ReleaseResult, read_release
from tests.conftest import RealSdk, ReleaseCatalogue

_RELEASE = "/releases/1"
_MASTER = "/masters/9"


def _result() -> ReleaseResult:
    with Invocation() as invocation:
        return read_release(invocation, 1, master_year=True)


class TestTheCliShowsTheSameResult:
    """Each output format of `get release` is made from the one result, for the
    requests `read_release()` sends."""

    @staticmethod
    def _run(sdk: RealSdk, flags: str) -> str:
        """The stdout of an uncached run, which read the release and its
        master once each."""
        sdk.sends.clear()
        argv = ["--fresh", "get", "release", "@r1", "--master-year", *flags.split()]
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code == 0, result.output
        assert result.stderr == "api: 2 requests\n"
        assert sdk.sends == [_RELEASE, _MASTER]
        return result.stdout

    @pytest.mark.parametrize(
        ("flags", "options"),
        [
            ("", {}),
            ("--compact", {"compact": True}),
            ("-v", {"verbose": True}),
        ],
    )
    @pytest.mark.usefixtures("release_catalogue")
    def test_text(self, real_sdk: RealSdk, flags: str, options: dict[str, Any]) -> None:
        result = _result()
        shown = format_release(
            result.release, master_year=result.master_year, **options
        )
        assert self._run(real_sdk, flags) == f"{shown}\n"
        assert "\x1b" not in shown

    @pytest.mark.parametrize(
        ("flags", "options"),
        [
            ("", {}),
            ("--compact", {"compact": True}),
            ("--include notes", {"include": ("notes",)}),
        ],
    )
    @pytest.mark.usefixtures("release_catalogue")
    def test_json_and_jsonl(
        self, real_sdk: RealSdk, flags: str, options: dict[str, Any]
    ) -> None:
        result = _result()
        document = project_release(
            result.release, master_year=result.master_year, **options
        )
        document = json.loads(json.dumps(document))
        assert json.loads(self._run(real_sdk, f"{flags} --json")) == document
        record = json.loads(self._run(real_sdk, f"{flags} --jsonl"))
        assert (record["kind"], record["result"]) == ("result", document)

    @pytest.mark.usefixtures("release_catalogue")
    def test_full(self, real_sdk: RealSdk) -> None:
        document = json.loads(self._run(real_sdk, "--json --full"))
        assert document == {**full_dump(_result().release), "master_year": 1959}

    def test_a_master_failure(
        self, release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
    ) -> None:
        release_catalogue.failing[_MASTER] = 404
        message = "Master @m9 not found."
        assert f"Master: @m9 · ✗ {message}" in self._run(real_sdk, "").splitlines()
        for flags in ("--json", "--json --full"):
            document = json.loads(self._run(real_sdk, flags))
            assert document["master_year_error"]["message"] == message
