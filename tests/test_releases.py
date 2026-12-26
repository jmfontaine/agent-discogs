"""Tests for `releases.read_release()`, called by a caller that is no CLI
command. `test_cli_release.py` covers what the CLI makes of its result."""

from __future__ import annotations

from typing import Any

import pytest
from discogs_sdk import (
    DiscogsAPIError,
    NotFoundError,
    RateLimitError,
    RequestBudgetExhaustedError,
)

from agent_discogs.client import Invocation
from agent_discogs.errors import Entity
from agent_discogs.formatting import format_release
from agent_discogs.json_output import full_dump
from agent_discogs.projections import project_release
from agent_discogs.releases import ReleaseResult, read_release
from tests.conftest import RealSdk, ReleaseCatalogue

_RELEASE = "/releases/1"
_MASTER = "/masters/9"


def _read(
    release_id: int = 1, *, master_year: bool = True, **options: Any
) -> ReleaseResult:
    with Invocation(**options) as invocation:
        return read_release(invocation, release_id, master_year=master_year)


class TestReadRelease:
    @pytest.mark.usefixtures("release_catalogue")
    def test_only_the_release_is_read_unless_asked(self, real_sdk: RealSdk) -> None:
        with Invocation() as invocation:
            result = read_release(invocation, 1)
            # Read already, not when a field is first shown.
            assert real_sdk.sends == [_RELEASE]
        assert result.release.master_id == 9
        assert (result.master_year, result.master_failure) == (None, None)
        assert real_sdk.sends == [_RELEASE]

    @pytest.mark.usefixtures("release_catalogue")
    def test_the_master_year_is_one_more_request(self, real_sdk: RealSdk) -> None:
        for _ in range(2):  # the second one is all cache hits
            result = _read()
            assert (result.master_year, result.master_failure) == (1959, None)
            assert real_sdk.sends == [_RELEASE, _MASTER]

    @pytest.mark.usefixtures("release_catalogue")
    def test_no_master_no_request(self, real_sdk: RealSdk) -> None:
        result = _read(2)
        assert (result.master_year, result.master_failure) == (None, None)
        assert real_sdk.sends == ["/releases/2"]

    def test_an_unknown_year_is_no_failure(
        self, release_catalogue: ReleaseCatalogue
    ) -> None:
        release_catalogue.master["year"] = 0
        result = _read()
        assert (result.master_year, result.master_failure) == (None, None)

    def test_a_missing_master_leaves_the_release(
        self, release_catalogue: ReleaseCatalogue
    ) -> None:
        release_catalogue.failing[_MASTER] = 404
        result = _read()
        assert result.release.id == 1
        assert result.master_year is None
        assert result.master_failure is not None
        assert result.master_failure.code == "not_found"
        assert result.master_failure.entity == Entity("master", "@m9")

    @pytest.mark.usefixtures("release_catalogue")
    def test_an_uncached_master_leaves_the_release(self, real_sdk: RealSdk) -> None:
        _read(master_year=False)
        result = _read(cache_scope="cache_only")
        assert result.release.id == 1
        assert result.master_failure is not None
        assert result.master_failure.code == "cache_miss"
        assert real_sdk.sends == [_RELEASE]

    @pytest.mark.parametrize(
        ("status", "error"), [(429, RateLimitError), (500, DiscogsAPIError)]
    )
    def test_any_other_master_failure_is_raised(
        self, release_catalogue: ReleaseCatalogue, status: int, error: type[Exception]
    ) -> None:
        release_catalogue.failing[_MASTER] = status
        with pytest.raises(error):
            _read()

    def test_a_failed_release_reads_no_master(
        self, release_catalogue: ReleaseCatalogue, real_sdk: RealSdk
    ) -> None:
        release_catalogue.failing[_RELEASE] = 404
        with pytest.raises(NotFoundError):
            _read()
        assert real_sdk.sends == [_RELEASE]

    @pytest.mark.usefixtures("release_catalogue")
    def test_a_spent_budget_is_not_an_unknown_year(self, real_sdk: RealSdk) -> None:
        with (
            Invocation() as invocation,
            invocation.client().request_budget(1),
            pytest.raises(RequestBudgetExhaustedError),
        ):
            read_release(invocation, 1, master_year=True)
        assert invocation.trace.refused
        assert real_sdk.sends == [_RELEASE]

    @pytest.mark.usefixtures("release_catalogue")
    def test_showing_a_result_sends_and_prints_nothing(
        self, real_sdk: RealSdk, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Bypassing the cache, so reading the release again would send.
        release = _read(cache_scope="no_cache").release
        sent = list(real_sdk.sends)
        assert "So What" in format_release(release)
        assert project_release(release)["ref"] == "@r1"
        assert full_dump(release)["id"] == 1
        assert real_sdk.sends == sent
        assert capsys.readouterr() == ("", "")
