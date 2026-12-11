from pathlib import Path

import pytest

from zendesk_mcp.config import ConfigurationError, Settings


def test_dotenv_and_environment_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / "settings.txt"
    env_file.write_text(
        "ZENDESK_SUBDOMAIN=local\nZENDESK_CLIENT_ID=local-id\n"
        "ZENDESK_CLIENT_SECRET=local-secret\nZENDESK_TIMEOUT_SECONDS=8\n",
        encoding="utf-8",
    )
    for key in (
        "SUBDOMAIN", "CLIENT_ID", "CLIENT_SECRET", "GRANT_TYPE", "TOKEN_EXPIRES_IN",
        "SCOPE", "TIMEOUT_SECONDS", "CONNECT_TIMEOUT_SECONDS", "MAX_RETRIES",
        "MAX_RETRY_WAIT_SECONDS",
    ):
        monkeypatch.delenv(f"ZENDESK_{key}", raising=False)
    monkeypatch.setenv("ZENDESK_CLIENT_SECRET", "process-secret")
    config = Settings.load(env_file)
    assert config.host == "local.zendesk.com"
    assert config.client_secret == "process-secret"
    assert config.timeout == 8
    assert "process-secret" not in repr(config)
    monkeypatch.setenv("ZENDESK_CLIENT_SECRET", "")
    with pytest.raises(ConfigurationError, match="CLIENT_SECRET"):
        Settings.load(env_file)


@pytest.mark.parametrize("overrides", [
    {"subdomain": "example.com"},
    {"subdomain": "good@bad"},
    {"client_secret": "secret://NOT_RESOLVED"},
    {"scope": "read tickets:write"},
    {"scope": "impersonate"},
    {"grant_type": "authorization_code"},
    {"expires_in": 299},
    {"timeout": float("inf")},
    {"max_retries": 6},
])
def test_invalid_configuration(overrides: dict[str, object]) -> None:
    values = {"subdomain": "sample", "client_id": "some-id", "client_secret": "some-secret"}
    with pytest.raises(ConfigurationError):
        Settings(**(values | overrides))
