"""scrubbed_child_env: secret-shaped vars never reach subprocess children."""
import subprocess
import sys

from server.engine_rebuild.confinement.child_env import scrubbed_child_env


def test_secret_shaped_vars_removed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-123")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-456")
    monkeypatch.setenv("MY_APP_TOKEN", "tok")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws")
    monkeypatch.setenv("PATH_SUFFIX_SAFE", "keep-me")
    env = scrubbed_child_env()
    for gone in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "MY_APP_TOKEN", "AWS_SECRET_ACCESS_KEY"):
        assert gone not in env
    assert env["PATH_SUFFIX_SAFE"] == "keep-me"
    assert "PATH" in env  # the child still functions


def test_child_process_cannot_see_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-live-secret")
    out = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ.get('ANTHROPIC_API_KEY', 'ABSENT'))"],
        env=scrubbed_child_env(), capture_output=True, text=True, timeout=30,
    )
    assert out.stdout.strip() == "ABSENT"


def test_plan_named_extra_patterns_removed(monkeypatch):
    """Lock the patterns the plan names beyond credential_scrubber's endswith list:
    the exact name AWS_ACCESS_KEY_ID (ends in _ID, not caught by the suffix set)
    and the *_SECRET* contains-match (a mid-name _SECRET_ that endswith misses).
    """
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIA-not-a-suffix-match")
    monkeypatch.setenv("MY_SECRET_VALUE", "mid-name-secret")
    monkeypatch.setenv("DB_PASSWORD", "pw")
    monkeypatch.setenv("SERVICE_CREDENTIALS", "creds")
    monkeypatch.setenv("REGION_NAME", "us-east-1")  # benign, must survive
    env = scrubbed_child_env()
    for gone in ("AWS_ACCESS_KEY_ID", "MY_SECRET_VALUE", "DB_PASSWORD", "SERVICE_CREDENTIALS"):
        assert gone not in env
    assert env["REGION_NAME"] == "us-east-1"


def test_local_additions_are_justified_not_redundant():
    """d2-CQ #3 / d2-Spec minor: pin the JUSTIFICATION for the two child-env-local
    rules -- the base suffix engine genuinely misses both names. If a future
    credential_scrubber change starts catching them, these flip and the local
    rules become removable."""
    from server.engine_rebuild.utils.credential_scrubber import is_credential_key

    assert is_credential_key("AWS_ACCESS_KEY_ID") is False   # ends _ID
    assert is_credential_key("MY_SECRET_VALUE") is False     # mid-name _SECRET_


def test_secret_contains_match_is_bounded_both_sides(monkeypatch):
    """d2-CQ #1 tripwire: the contains-match is *_SECRET_* (bounded), so
    non-credential names containing 'secret' as a word-fragment survive the
    scrub; names ENDING in _secret stay covered by the suffix engine."""
    monkeypatch.setenv("COMPANY_SECRETARY_EMAIL", "a@b.c")
    monkeypatch.setenv("AWS_SECRETSMANAGER_REGION", "us-east-1")
    monkeypatch.setenv("CLIENT_SECRET", "must-still-go")  # suffix engine's catch
    env = scrubbed_child_env()
    assert env["COMPANY_SECRETARY_EMAIL"] == "a@b.c"
    assert env["AWS_SECRETSMANAGER_REGION"] == "us-east-1"
    assert "CLIENT_SECRET" not in env


def test_a_numbered_backup_key_never_reaches_a_child(monkeypatch):
    """safetyshoulds 5: the backup-key names key rotation invites."""
    for name in ("OPENAI_API_KEY_2", "API_KEY2", "GITHUB_TOKEN1", "DB_PASSWORD_02"):
        monkeypatch.setenv(name, "sk-backup")
    monkeypatch.setenv("PYTHON3", "keep-me")
    env = scrubbed_child_env()
    for name in ("OPENAI_API_KEY_2", "API_KEY2", "GITHUB_TOKEN1", "DB_PASSWORD_02"):
        assert name not in env, name
    assert env["PYTHON3"] == "keep-me"


def test_a_tokens_variable_is_judged_by_its_value(monkeypatch):
    """safetyshoulds 4 for the environment: every value is text, so a count is
    digits (or nothing) and anything else is a list of secrets."""
    monkeypatch.setenv("GITHUB_TOKENS", "ghp_a,ghp_b")
    monkeypatch.setenv("HF_TOKENS", "hf_x")
    monkeypatch.setenv("TOKENS", "x")
    monkeypatch.setenv("MAX_TOKENS", "4096")
    monkeypatch.setenv("THINKING_TOKENS", " 12 ")
    monkeypatch.setenv("BUDGET_TOKENS", "")
    monkeypatch.setenv("MY_SECRET_TOKENS", "5")     # the *_SECRET_* rule still wins
    env = scrubbed_child_env()
    for gone in ("GITHUB_TOKENS", "HF_TOKENS", "TOKENS", "MY_SECRET_TOKENS"):
        assert gone not in env, gone
    assert env["MAX_TOKENS"] == "4096"
    assert env["THINKING_TOKENS"] == " 12 "
    assert env["BUDGET_TOKENS"] == ""


def test_a_credential_kind_of_tokens_never_reaches_a_child_whatever_its_value(monkeypatch):
    """CQ round 2, item 2: a name whose words already say credential (plain
    TOKENS, ACCESS_TOKENS, API_TOKENS, SESSION_TOKENS ...) is scrubbed by its
    name, as before this job -- a digits-only token is still a token. The value
    decides only for the other *TOKENS names (MAX_TOKENS kept, GITHUB_TOKENS
    judged by what it holds)."""
    from server.engine_rebuild.confinement.child_env import is_secret_env_var

    kinds = ("TOKENS", "ACCESS_TOKENS", "API_TOKENS", "BOT_TOKENS", "AUTH_TOKENS",
             "SESSION_TOKENS", "SessionTokens", "api_tokens_2", "ACCESS_TOKENS_V2")
    for name in kinds:
        for value in ("123456", "", " 12 ", "tok_x"):
            assert is_secret_env_var(name, value), (name, value)
    # Windows upper-cases the names os.environ holds, so only names that keep
    # their word breaks when upper-cased are set here (SessionTokens would
    # arrive as one word, SESSIONTOKENS -- see the handback's open finding).
    set_names = [name for name in kinds if name.upper() == name or "_" in name]
    for name in set_names:
        monkeypatch.setenv(name, "123456")
    monkeypatch.setenv("MAX_TOKENS", "4096")
    monkeypatch.setenv("GITHUB_TOKENS", "123456")
    env = scrubbed_child_env()
    for name in set_names:
        assert name.upper() not in {k.upper() for k in env}, name
    assert env["MAX_TOKENS"] == "4096"
    assert env["GITHUB_TOKENS"] == "123456"          # value decides: a count
    assert is_secret_env_var("GITHUB_TOKENS", "ghp_a")
    assert not is_secret_env_var("MAX_TOKENS", "")
