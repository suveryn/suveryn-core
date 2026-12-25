"""What the gateway's variables mean, where a wrong reading would matter most (suveryn-tracker#187): the words that
turn sign-in off, the choices an office is provisioned with, and where the gateway listens."""

import pytest
from suveryn_api_gateway.auth import AuthSettings
from suveryn_api_gateway.cases import CaseSettings
from suveryn_api_gateway.conversations import ConversationSettings
from suveryn_api_gateway.ratelimit import RateLimits
from suveryn_api_gateway.settings import BackupFiles, GatewaySettings, RunSettings
from suveryn_api_gateway.usage import UsageSettings
from suveryn_limits import limits


def test_sign_in_is_off_for_off_and_bearer_tokens_on_for_on(monkeypatch):
    monkeypatch.setenv("SUVERYN_AUTH", "OFF")
    monkeypatch.setenv("SUVERYN_AUTH_BEARER", "On")
    made = AuthSettings.from_env()
    assert made.disabled is True and made.bearer is True
    monkeypatch.setenv("SUVERYN_AUTH", "on")
    monkeypatch.setenv("SUVERYN_AUTH_BEARER", "off")
    made = AuthSettings.from_env()
    assert made.disabled is False and made.bearer is False
    monkeypatch.setenv("SUVERYN_API_DOCS", "on")
    assert GatewaySettings.from_env().api_docs is True


@pytest.mark.parametrize("word", ["false", "0", "no", "n", "f", "disabled", "of", "true", "1", "yes"])
def test_no_other_word_switches_sign_in_or_bearer_tokens_the_gateway_stops(monkeypatch, word):
    for settings, name in ((AuthSettings, "SUVERYN_AUTH"), (AuthSettings, "SUVERYN_AUTH_BEARER"), (GatewaySettings, "SUVERYN_API_DOCS")):
        monkeypatch.setenv(name, word)
        with pytest.raises(ValueError, match=name):
            settings.from_env()
        monkeypatch.delenv(name)


def test_no_variable_sets_the_token_algorithms(monkeypatch):
    for name in ("algorithms", "ALGORITHMS", "SUVERYN_ALGORITHMS", "SUVERYN_OIDC_ALGORITHMS"):
        monkeypatch.setenv(name, '["none"]')
    assert AuthSettings.from_env().algorithms == ("RS256",)


def test_the_sign_in_services_addresses_lose_their_last_slash_and_its_secret_isnt_printed(monkeypatch):
    monkeypatch.setenv("SUVERYN_OIDC_ISSUER", "http://keycloak/realms/suveryn/")
    monkeypatch.setenv("SUVERYN_PUBLIC_URL", "https://suveryn.office.test/")
    monkeypatch.setenv("SUVERYN_OIDC_CLIENT_SECRET", "a-test-secret")
    made = AuthSettings.from_env()
    assert (made.issuer, made.public_url) == ("http://keycloak/realms/suveryn", "https://suveryn.office.test")
    assert made.client_secret == "a-test-secret" and "a-test-secret" not in repr(made)


def test_an_offices_choices_are_read_in_any_case_and_a_wrong_one_stops_the_gateway(monkeypatch):
    monkeypatch.setenv("SUVERYN_CASES_DEFAULT_ACCESS", " Office ")
    monkeypatch.setenv("SUVERYN_CASES_KEEP", "1Y")
    monkeypatch.setenv("SUVERYN_CONVERSATIONS_KEEP", " ")
    made = CaseSettings.from_env()
    assert (made.default_access, made.keep, made.conversations_keep) == ("office", "1y", "manual")
    assert ConversationSettings.from_env().keep == "manual"
    for name, value in (("SUVERYN_CASES_DEFAULT_ACCESS", "everyone"), ("SUVERYN_CASES_KEEP", "2y")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=name):
            CaseSettings.from_env()
        monkeypatch.delenv(name)


def test_what_an_administrator_chose_since_goes_on_top():
    made = CaseSettings(default_access="members").with_overrides({"default_access": "office", "keep": "nonsense"})
    assert made.default_access == "office" and made.keep == "manual"


def test_numbers_that_make_no_sense_stop_the_gateway(monkeypatch):
    for settings, name, value in ((RateLimits, "SUVERYN_RATE_CHAT", "-1"), (UsageSettings, "SUVERYN_USAGE_KEEP_MONTHS", "0"),
                                  (GatewaySettings, "SUVERYN_PORT", "70000"), (RunSettings, "SUVERYN_PLAYBOOK_RUNS", "four")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=name):
            settings.from_env()
        monkeypatch.delenv(name)


def test_defaults_are_the_registers_and_the_appliances_places(monkeypatch):
    for name in ("SUVERYN_RATE_CHAT", "SUVERYN_PLAYBOOK_RUNS", "SUVERYN_LOG_LEVEL", "SUVERYN_HOST", "SUVERYN_BACKUP_STATUS"):
        monkeypatch.delenv(name, raising=False)
    assert RateLimits.from_env().chat == limits.ratelimit.chat_requests
    assert RunSettings.from_env().at_once == limits.run.at_once_runs
    assert (GatewaySettings.from_env().host, GatewaySettings.from_env().log_level) == ("127.0.0.1", "INFO")
    assert str(BackupFiles.from_env().status) == "/var/lib/suveryn/backup/status.json"
    monkeypatch.setenv("SUVERYN_LOG_LEVEL", "chatty")
    assert GatewaySettings.from_env().log_level == "INFO"  # a mistyped level never stops the gateway
