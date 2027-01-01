"""Tests for `auth login`, `auth logout` and `auth whoami`, against the fake
Keychain and the real SDK client over a mock transport."""

from __future__ import annotations

import json
import re

import click
import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs import stored_token
from agent_discogs.cli import cli
from agent_discogs.client import Invocation
from agent_discogs.commands import auth
from agent_discogs.errors import OperationError, classify
from agent_discogs.stored_token import StoredTokenError
from tests.conftest import USER_AGENT, FakeKeychain, RealSdk, json_error, text_error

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

    @pytest.mark.parametrize(
        ("answer", "code", "status", "retryable", "delay"),
        [
            ("refused", "connection_error", None, True, None),
            ("quoted", "connection_error", None, False, None),
            ("proxy", "connection_error", None, False, None),
            (401, "invalid_argument", None, None, None),
            (403, "forbidden", 403, False, None),
            (404, "not_found", 404, False, None),
            (429, "rate_limited", 429, True, 30),
            (500, "api_error", 500, True, None),
            (200, "bad_response", None, True, None),
        ],
    )
    def test_failed_login_keeps_no_request_or_response(
        self,
        answer: int | str,
        code: str,
        status: int | None,
        retryable: bool | None,
        delay: int | None,
    ) -> None:
        def _fail(request: httpx2.Request) -> httpx2.Response:
            header = request.headers["Authorization"]
            assert _ENTERED in header
            if answer == "refused":
                raise httpx2.ConnectError("Connection refused", request=request)
            if answer == "quoted":
                raise httpx2.LocalProtocolError(
                    f"Illegal header value {header!r}", request=request
                )
            message = f"Gateway rejected {header} on route 3"
            if answer == "proxy":
                raise httpx2.ProxyError(message, request=request)
            assert isinstance(answer, int)
            if answer == 200:
                return httpx2.Response(answer, text=message)
            return httpx2.Response(
                answer, json={"message": message}, headers={"Retry-After": "30"}
            )

        self.sdk.respond = _fail
        expected = StoredTokenError if answer == 401 else OperationError
        with Invocation() as invocation, pytest.raises(expected) as caught:
            stored_token.store(invocation, _ENTERED)
        error = caught.value
        assert (error.__cause__, error.__context__) == (None, None)
        assert _ENTERED not in f"{error} {error!r} {vars(error)!r}"
        failure = classify(invocation, error)
        assert (
            failure.code,
            failure.status,
            failure.retryable,
            failure.retry_after,
        ) == (
            code,
            status,
            retryable,
            delay,
        )
        if delay:
            budget = invocation.trace.budget()
            assert budget is not None
            assert budget["retry_after"] == delay

        for flags in ([], ["--debug"]):
            result = CliRunner().invoke(cli, [*flags, "auth", "login"], input=_ENTERED)
            assert result.exit_code == 1
            assert result.stdout == ""
            _hides_the_token(result)
            if answer in ("proxy", 500):
                message = "Gateway rejected Discogs token=(hidden) on route 3"
                assert message in result.stderr
            if flags:
                assert "[sdk]" in result.stderr
        assert self.sdk.sends == ["/oauth/identity"] * 3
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
        "have. Set DISCOGS_TOKEN in your shell instead (in PowerShell, "
        "use $env:DISCOGS_TOKEN). Get a token at discogs.com/settings/developers.\n"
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


_APP = {"DISCOGS_CONSUMER_KEY": "app-key", "DISCOGS_CONSUMER_SECRET": "app-s3cr3t"}
_OAUTH = {
    **_APP,
    "DISCOGS_ACCESS_TOKEN": "0auth-T0k3n",
    "DISCOGS_ACCESS_TOKEN_SECRET": "0auth-s3cr3t",
}
_TOKEN = {"DISCOGS_TOKEN": "env-T0k3n"}
_STORED_TOKEN = "stored-T0k3n"  # noqa: S105  # placeholder, never reaches Discogs
_OTHER_TOKEN = {"DISCOGS_TOKEN": "other-T0k3n"}
_REVOKED = {"DISCOGS_TOKEN": "revoked-T0k3n"}
_SECRETS = (
    _STORED_TOKEN,
    *(v for env in (_OAUTH, _TOKEN, _OTHER_TOKEN, _REVOKED) for v in env.values()),
)
# The account behind each token Discogs accepts, by the credential it is sent.
_ACCOUNTS = {
    "env-T0k3n": "env_fan",
    "other-T0k3n": "other_fan",
    "0auth-T0k3n": "oauth_fan",
    _STORED_TOKEN: "stored_fan",
}
_IDENTITY = "/oauth/identity"


class TestWhoami:
    @pytest.fixture(autouse=True)
    def _real_client(
        self,
        real_sdk: RealSdk,
        fake_keychain: FakeKeychain,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.sdk = real_sdk
        self.keychain = fake_keychain
        self.monkeypatch = monkeypatch
        monkeypatch.delenv("DISCOGS_TOKEN")

        def _identity(request: httpx2.Request) -> httpx2.Response:
            sent = request.headers["Authorization"]
            found = re.search(r'token="?([\w-]+)', sent)
            assert found
            username = _ACCOUNTS.get(found[1])
            if username is None:
                return httpx2.Response(401, json={"message": "Invalid token."})
            return httpx2.Response(200, json={"id": 1, "username": username})

        real_sdk.respond = _identity

    def _set(self, env: dict[str, str]) -> None:
        for name, value in env.items():
            self.monkeypatch.setenv(name, value)

    @pytest.mark.parametrize(
        "env", [_TOKEN, _OAUTH, {}], ids=["token", "oauth", "stored"]
    )
    def test_echoed_credentials_are_hidden_from_the_log_and_json(
        self, env: dict[str, str]
    ) -> None:
        self.keychain.stored = _STORED_TOKEN
        self._set(env)
        values = list(env.values()) or [_STORED_TOKEN]

        def _proxy(request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ProxyError(
                f"proxy: {'/'.join(values)} denied", request=request
            )

        self.sdk.respond = _proxy
        result = self._whoami("--debug", json_output=True)
        message = "proxy: " + "/".join(["(hidden)"] * len(values)) + " denied"
        assert json_error(result)["message"] == f"Connection error: {message}"
        assert message in result.stderr

    def test_proxy_quotes_the_oauth_header_and_decoded_secrets(self) -> None:
        """Both keys are prefixes of their secrets, including on the wire."""
        self._set(
            {
                "DISCOGS_CONSUMER_KEY": "app/name",
                "DISCOGS_CONSUMER_SECRET": "app/name+private",
                "DISCOGS_ACCESS_TOKEN": "user/name",
                "DISCOGS_ACCESS_TOKEN_SECRET": "user/name&private",
            }
        )

        def _proxy(request: httpx2.Request) -> httpx2.Response:
            header = request.headers["Authorization"]
            message = f"denied: app/name+private and user%2Fname%26private; {header}"
            raise httpx2.ProxyError(message, request=request)

        self.sdk.respond = _proxy
        result = self._whoami("--debug", json_output=True)
        message = json_error(result)["message"]
        # The panel names a cache under /private on macOS. Only the log has
        # the complete header; the error message cuts off at 200 characters.
        log = next(line for line in result.stderr.splitlines() if "denied:" in line)
        for text in (message, log):
            assert "denied: (hidden) and (hidden)" in text
            assert 'oauth_consumer_key="(hidden)"' in text
            assert "private" not in text
        assert 'oauth_token="(hidden)"' in log
        assert 'oauth_signature="(hidden)%26(hidden)"' in log

    def _whoami(self, *flags: str, json_output: bool = False) -> Result:
        """Run it, checking that neither stream shows a credential."""
        argv = [*flags, "auth", "whoami", *(["--json"] if json_output else [])]
        result = CliRunner().invoke(cli, argv)
        for secret in _SECRETS:
            assert secret not in result.stdout
            assert secret not in result.stderr
        return result

    @pytest.mark.parametrize("debug", [False, True])
    @pytest.mark.parametrize(
        ("env", "text", "document"),
        [
            (
                _TOKEN,
                "User: env_fan\nAuth: token (from the environment)\n",
                {"username": "env_fan", "auth_mode": "token", "source": "environment"},
            ),
            (
                _OAUTH,
                "User: oauth_fan\nAuth: oauth (from the environment)\n",
                {
                    "username": "oauth_fan",
                    "auth_mode": "oauth",
                    "source": "environment",
                },
            ),
            (
                {},
                "User: stored_fan\nAuth: token (from the macOS Keychain)\n",
                {"username": "stored_fan", "auth_mode": "token", "source": "keychain"},
            ),
        ],
        ids=["token", "oauth", "stored"],
    )
    def test_names_the_account_requests_use(
        self, env: dict[str, str], text: str, document: dict[str, str], debug: bool
    ) -> None:
        """The environment wins over the stored token, which it never reads;
        one identity request, then none while its response is cached."""
        self.keychain.stored = _STORED_TOKEN
        self._set(env)
        flags = ["--debug"] if debug else []
        cold = self._whoami(*flags)
        assert cold.exit_code == 0, cold.output
        assert cold.stdout == text
        assert "api: 1 request\n" in cold.stderr
        warm = self._whoami(*flags, json_output=True)
        assert warm.exit_code == 0, warm.output
        assert json.loads(warm.stdout) == document
        assert "api: 0 requests · cached\n" in warm.stderr
        assert self.sdk.sends == [_IDENTITY]
        assert len(self.keychain.calls) == (0 if env else 2)

    def test_works_without_the_keychain(self) -> None:
        """As on any system but macOS."""
        self.monkeypatch.setattr("agent_discogs.keychain.available", lambda: False)
        self._set(_TOKEN)
        result = self._whoami()
        assert result.exit_code == 0, result.output
        assert result.stdout.startswith("User: env_fan\n")

    @pytest.mark.parametrize(
        ("env", "problem"),
        [
            ({}, "no credentials are set"),
            (_APP, "a consumer key/secret identifies an app, not a user"),
        ],
        ids=["none", "consumer"],
    )
    def test_credentials_without_a_user_send_nothing(
        self, env: dict[str, str], problem: str
    ) -> None:
        self._set(env)
        message = f"auth whoami reads your own Discogs account, but {problem}."
        assert text_error(self._whoami()).startswith(f"✗ {message}\n")
        error = json_error(self._whoami(json_output=True))
        assert (error["code"], error["message"]) == ("auth_required", message)
        assert self.sdk.sends == []

    def test_a_rejected_token_never_falls_back_to_the_stored_one(self) -> None:
        self.keychain.stored = _STORED_TOKEN
        self._set(_REVOKED)
        assert text_error(self._whoami()).startswith(
            "✗ Authentication failed with DISCOGS_TOKEN.\n"
        )
        error = json_error(self._whoami(json_output=True))
        assert (error["code"], error["status"]) == ("auth_required", 401)
        assert self.sdk.sends == [_IDENTITY] * 2
        assert self.keychain.calls == []

    @pytest.mark.parametrize("override", [False, True], ids=["stored", "environment"])
    def test_fresh_verification_after_revocation(self, override: bool) -> None:
        self.keychain.stored = _STORED_TOKEN
        if override:
            self._set(_TOKEN)
        username = "env_fan" if override else "stored_fan"
        token = _TOKEN["DISCOGS_TOKEN"] if override else _STORED_TOKEN
        assert self._whoami().stdout.startswith(f"User: {username}\n")
        assert self._whoami("--fresh").stdout.startswith(f"User: {username}\n")
        self.monkeypatch.delitem(_ACCOUNTS, token)
        assert self._whoami().stdout.startswith(f"User: {username}\n")
        assert self.sdk.sends == [_IDENTITY] * 2
        error = json_error(self._whoami("--fresh", json_output=True))
        assert (error["code"], error["status"]) == ("auth_required", 401)
        assert self.sdk.sends == [_IDENTITY] * 3
        if override:
            assert "unset DISCOGS_TOKEN" in error["hint"]
            assert "override" in error["hint"]
            assert "auth login" not in error["hint"]
            assert self.keychain.calls == []
        else:
            assert "agent-discogs auth login" in error["hint"]

    def test_a_token_never_gets_another_accounts_answer(self) -> None:
        """A cached answer belongs to the credentials that fetched it."""
        for env, username in (
            (_TOKEN, "env_fan"),
            (_OTHER_TOKEN, "other_fan"),
            (_TOKEN, "env_fan"),
        ):
            self._set(env)
            assert self._whoami().stdout.startswith(f"User: {username}\n")
        assert self.sdk.sends == [_IDENTITY] * 2

    def test_cached_and_fresh(self) -> None:
        self._set(_TOKEN)
        miss = json_error(self._whoami("--cached", json_output=True))
        assert miss["code"] == "cache_miss"
        assert self.sdk.sends == []
        assert self._whoami().exit_code == 0
        self.monkeypatch.setitem(_ACCOUNTS, "env-T0k3n", "renamed_fan")
        assert self._whoami("--cached").stdout.startswith("User: env_fan\n")
        assert self.sdk.sends == [_IDENTITY]
        assert self._whoami("--fresh").stdout.startswith("User: renamed_fan\n")
        assert self.sdk.sends == [_IDENTITY] * 2

    def test_a_keychain_that_cannot_be_read(self) -> None:
        self.keychain.fail("security: User interaction is not allowed.")
        message = (
            "macOS Keychain error: could not read the stored token: security: "
            "User interaction is not allowed."
        )
        assert text_error(self._whoami()).startswith(f"✗ {message}\n")
        error = json_error(self._whoami(json_output=True))
        assert (error["code"], error["message"]) == ("keychain_error", message)
        assert self.sdk.sends == []
