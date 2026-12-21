"""Tests for `auth login` and `auth logout`, against the fake Keychain and the
real SDK client over a mock transport."""

from __future__ import annotations

import click
import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs import cli
from agent_discogs.commands import auth
from tests.conftest import USER_AGENT, FakeKeychain, RealSdk

_ENTERED = "s3cr3t-T0k3n"
_STORED = "Logged in as vinyl_fan: token stored in the macOS Keychain."
_REJECTED = (
    "✗ Discogs rejected this token, so nothing was stored. Check it, or generate "
    "a new one at discogs.com/settings/developers."
)
_UNDER_CACHED = (
    "✗ auth login must check the token with Discogs, so it cannot run under "
    "--cached. Run it without --cached.\n"
)
_ENV_NOTE = (
    "Note: this shell's DISCOGS_* variables (token) are used instead of the "
    "stored token; unset them to use it."
)


def _hides_the_token(result: Result) -> None:
    assert _ENTERED not in result.stdout
    assert _ENTERED not in result.stderr


class TestLogin:
    @pytest.fixture(autouse=True)
    def _real_client(self, real_sdk: RealSdk, fake_keychain: FakeKeychain) -> None:
        self.sdk = real_sdk
        self.keychain = fake_keychain
        self.authorization: list[str | None] = []

        def _identity(request: httpx2.Request) -> httpx2.Response:
            self.authorization.append(request.headers.get("Authorization"))
            return httpx2.Response(200, json={"id": 1, "username": "vinyl_fan"})

        real_sdk.respond = _identity

    def _login(self, entered: str = f"{_ENTERED}\n") -> Result:
        result = CliRunner().invoke(cli, ["auth", "login"], input=entered)
        _hides_the_token(result)
        return result

    def test_checks_the_piped_token_and_stores_it(self) -> None:
        result = self._login()
        assert result.exit_code == 0, result.output
        # The entered token, not the DISCOGS_TOKEN real_sdk exports.
        assert self.authorization == [f"Discogs token={_ENTERED}"]
        assert self.sdk.sends == ["/oauth/identity"]
        assert self.sdk.user_agents == [USER_AGENT]
        assert self.keychain.stored == _ENTERED
        assert result.stdout.splitlines() == [_STORED, _ENV_NOTE]

    def test_no_note_without_environment_credentials(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DISCOGS_TOKEN")
        result = self._login()
        assert result.exit_code == 0, result.output
        assert result.stdout.splitlines() == [_STORED]

    def test_a_rejected_token_is_not_stored(self) -> None:
        self.sdk.respond = lambda _request: httpx2.Response(
            401, json={"message": "You must authenticate to access this resource."}
        )
        result = self._login()
        assert result.exit_code == 1
        assert result.stderr.splitlines()[0] == _REJECTED
        assert result.stdout == ""
        assert self.keychain.stored is None

    def test_a_failed_request_stores_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The hint describes the entered token, not the environment or the
        Keychain, which login never reads, even when it is locked."""
        monkeypatch.delenv("DISCOGS_TOKEN")
        self.keychain.fail("security: User interaction is not allowed.")
        self.sdk.respond = lambda _request: httpx2.Response(
            429, json={}, headers={"Retry-After": "30"}
        )
        result = self._login()
        assert result.exit_code == 1
        assert result.stderr.splitlines()[:2] == [
            "✗ Rate limit exceeded.",
            (
                "  Retry in 30s. Discogs allows 60 req/min for the credentials "
                "in use (token)."
            ),
        ]
        assert self.keychain.calls == []

    def test_a_keychain_that_refuses_the_token(self) -> None:
        self.keychain.fail("security: The user name or passphrase is not correct.")
        result = self._login()
        assert result.exit_code == 1
        assert result.stderr.splitlines()[:2] == [
            (
                "✗ macOS Keychain error: could not store the token: security: The user "
                "name or passphrase is not correct."
            ),
            "  Unlock the login keychain and retry.",
        ]
        assert self.keychain.stored is None

    @pytest.mark.parametrize(
        ("entered", "message"),
        [
            (
                "",
                (
                    "✗ No token on stdin: pipe one in, or run agent-discogs auth login "
                    "at a terminal to be asked for it."
                ),
            ),
            (
                f"{_ENTERED} {_ENTERED}\n",
                (
                    "✗ That is not a Discogs token: it holds a space, a control "
                    "character or a non-ASCII character. Nothing was stored."
                ),
            ),
            (
                f"{_ENTERED}é\n",
                (
                    "✗ That is not a Discogs token: it holds a space, a control "
                    "character or a non-ASCII character. Nothing was stored."
                ),
            ),
        ],
        ids=["empty", "space", "non-ascii"],
    )
    def test_refuses_before_any_request(self, entered: str, message: str) -> None:
        result = self._login(entered)
        assert result.exit_code == 1
        assert result.stderr == f"{message}\n"
        assert self.sdk.sends == []
        assert self.keychain.calls == []

    def test_asks_at_a_terminal_with_hidden_input(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[dict[str, object]] = []

        def _prompt(text: str, **kwargs: object) -> str:
            asked.append({"text": text, **kwargs})
            return f"  {_ENTERED}  "

        monkeypatch.setattr(auth, "_interactive", lambda: True)
        monkeypatch.setattr(click, "prompt", _prompt)
        result = self._login("")
        assert result.exit_code == 0, result.output
        assert asked == [
            {"text": "Discogs token (input hidden)", "hide_input": True, "err": True}
        ]
        assert result.stderr.startswith(
            "Generate a token at https://www.discogs.com/settings/developers, "
            "then paste it here.\n"
        )
        assert self.keychain.stored == _ENTERED

    def test_refuses_under_cached(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _no_read() -> bool:
            pytest.fail("the token was read")

        monkeypatch.setattr(auth, "_interactive", _no_read)
        result = CliRunner().invoke(
            cli, ["--cached", "auth", "login"], input=f"{_ENTERED}\n"
        )
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == _UNDER_CACHED
        assert self.sdk.sends == []
        assert self.keychain.calls == []
        assert self.keychain.stored is None

    def test_ctrl_c_at_the_prompt_stores_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _abort(*_args: object, **_kwargs: object) -> str:
            raise click.Abort

        monkeypatch.setattr(auth, "_interactive", lambda: True)
        monkeypatch.setattr(click, "prompt", _abort)
        result = self._login("")
        assert result.exit_code == 1
        assert "Aborted!" in result.stderr
        assert self.sdk.sends == []
        assert self.keychain.stored is None


class TestLogout:
    def test_removes_the_stored_token(self, fake_keychain: FakeKeychain) -> None:
        fake_keychain.stored = _ENTERED
        result = CliRunner().invoke(cli, ["auth", "logout"])
        assert result.exit_code == 0, result.output
        assert result.stdout == "Token removed from the macOS Keychain.\n"
        assert fake_keychain.stored is None
        _hides_the_token(result)

    def test_works_under_cached(
        self, fake_keychain: FakeKeychain, real_sdk: RealSdk
    ) -> None:
        """It sends no request, so --cached changes nothing."""
        fake_keychain.stored = _ENTERED
        result = CliRunner().invoke(cli, ["--cached", "auth", "logout"])
        assert result.exit_code == 0, result.output
        assert result.stdout.splitlines() == [
            "Token removed from the macOS Keychain.",
            # real_sdk exports DISCOGS_TOKEN.
            (
                "Note: this shell's DISCOGS_* variables (token) still authenticate "
                "requests."
            ),
        ]
        assert fake_keychain.stored is None
        assert real_sdk.sends == []

    def test_nothing_stored(
        self, fake_keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DISCOGS_TOKEN", "t")
        result = CliRunner().invoke(cli, ["auth", "logout"])
        assert result.exit_code == 0, result.output
        assert result.stdout.splitlines() == [
            "No token is stored in the macOS Keychain.",
            (
                "Note: this shell's DISCOGS_* variables (token) still authenticate "
                "requests."
            ),
        ]
        assert len(fake_keychain.calls) == 1

    def test_a_keychain_that_cannot_remove_it(
        self, fake_keychain: FakeKeychain
    ) -> None:
        fake_keychain.fail("security: denied")
        result = CliRunner().invoke(cli, ["auth", "logout"])
        assert result.exit_code == 1
        assert result.stderr == (
            "✗ macOS Keychain error: could not remove the stored token: "
            "security: denied\n  Unlock the login keychain and retry.\n"
        )


@pytest.mark.parametrize("command", ["login", "logout"])
def test_refuses_without_the_keychain(command: str, real_sdk: RealSdk) -> None:
    result = CliRunner().invoke(cli, ["auth", command], input=f"{_ENTERED}\n")
    assert result.exit_code == 1
    assert result.stderr == (
        f"✗ auth {command} uses the macOS Keychain, which this system does not "
        "have. Set the token in the environment instead: export "
        "DISCOGS_TOKEN=<token> (discogs.com/settings/developers).\n"
    )
    assert real_sdk.sends == []


def test_refuses_under_cached_before_looking_for_the_keychain(
    real_sdk: RealSdk,
) -> None:
    """The same refusal on a system without the Keychain."""
    result = CliRunner().invoke(
        cli, ["--cached", "auth", "login"], input=f"{_ENTERED}\n"
    )
    assert result.exit_code == 1
    assert result.stderr == _UNDER_CACHED
    assert real_sdk.sends == []
