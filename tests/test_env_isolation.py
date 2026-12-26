"""The suite's results must not depend on what the developer's shell exports,
what their macOS Keychain holds or what their collector profile says.

`AGENT_DISCOGS_DEBUG` adds the debug panel to stderr, which CliRunner mixes
into `result.output`, and the `DISCOGS_*` variables and a token stored by
`auth login` pick who the SDK authenticates as. Offline tests run without
them; live tests need them. No test needs the profile.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import ISOLATED_ENV, REPO_ROOT

_INNER_TESTS = f"""
import os
import sys

import pytest

from agent_discogs import collector_profile, keychain

NAMES = {ISOLATED_ENV!r}


def no_profile() -> bool:
    return collector_profile.read() is None


def test_offline_sees_none() -> None:
    assert [n for n in NAMES if n in os.environ] == []
    assert keychain.available() is False
    assert no_profile()


@pytest.mark.live
def test_live_sees_all() -> None:
    assert [n for n in NAMES if os.environ.get(n) != "from-shell"] == []
    assert keychain.available() is (sys.platform == "darwin")
    assert no_profile()
"""


def test_offline_tests_drop_shell_env_and_live_tests_keep_it(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in ISOLATED_ENV:
        monkeypatch.setenv(name, "from-shell")
    developer = tmp_path / "developer"
    (developer / "agent-discogs").mkdir(parents=True)
    (developer / "agent-discogs" / "collector.md").write_text("Only shellac.")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(developer))
    # The conftest imports `evals`, which only the repository has.
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
    pytester.makeconftest(Path(__file__).with_name("conftest.py").read_text())
    pytester.makeini("[pytest]\nmarkers =\n    live: hits the real Discogs API\n")
    pytester.makepyfile(_INNER_TESTS)

    # In a subprocess: in this one, this test's own `_isolate_env` has already
    # replaced `keychain.available`, which the inner live test must not see.
    pytester.runpytest_subprocess("-p", "no:cacheprovider").assert_outcomes(passed=2)
