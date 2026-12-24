import pytest

from opsagent.investigators import ClaudeCode
from opsagent.models import InvestigatorError

OPTIONS = {"auth": "subscription", "base_url": "http://gateway:4000"}


def environment(monkeypatch, tmp_path, **options):
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "ALERT"):
        monkeypatch.setenv(name, "x")
    return ClaudeCode(OPTIONS | options).environment(tmp_path / "kubeconfig")


def test_subscription_goes_straight_to_anthropic(monkeypatch, tmp_path):
    env = environment(monkeypatch, tmp_path)
    assert "CLAUDE_CODE_OAUTH_TOKEN" in env
    assert not {"ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "GITHUB_TOKEN", "ALERT"} & env.keys()


def test_gateway_never_gets_the_subscription_token(monkeypatch, tmp_path):
    env = environment(monkeypatch, tmp_path, auth="gateway")
    assert env["ANTHROPIC_BASE_URL"] == "http://gateway:4000" and "ANTHROPIC_AUTH_TOKEN" in env
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env


def test_missing_token_stops_the_run(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    with pytest.raises(InvestigatorError, match="CLAUDE_CODE_OAUTH_TOKEN"):
        ClaudeCode(OPTIONS).environment(tmp_path)


@pytest.mark.parametrize("line", ["", '{"type":"result","is_error":true,"result":"rate limit"}',
                                  '{"type":"result","subtype":"error_max_turns"}'])
def test_failed_runs_never_count_as_a_report(line):
    with pytest.raises(InvestigatorError):
        ClaudeCode.parse(line)
