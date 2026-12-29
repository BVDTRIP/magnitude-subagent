"""Unit tests for non-bypassable secret-path detection and output redaction."""

from __future__ import annotations

import pytest

from magnitude_subagent.secret_paths import (
    SecretHit,
    detect_secret_access,
    normalize_for_secrets,
    redact_secret_lines,
    secret_path_reason,
)


def test_env_files_block_real_secrets_but_allow_examples() -> None:
    blocked = [
        ".env",
        "app/.env",
        ".env.local",
        ".env.production",
        ".env.staging",
        ".env.dev",
        "../.env.production",
        "C:\\repo\\.env.secret",
    ]
    for path in blocked:
        reason = secret_path_reason(path)
        assert reason is not None, f"expected {path!r} to be blocked"

    allowed = [
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
        ".env.defaults",
        "config/.env.example",
        "../.env.template",
        "C:\\repo\\.env.sample",
        "src/environment.py",
        "README.md",
    ]
    for path in allowed:
        reason = secret_path_reason(path)
        assert reason is None, f"expected {path!r} to be allowed, got {reason!r}"


def test_home_normalization_across_posix_and_windows() -> None:
    assert normalize_for_secrets(
        "%USERPROFILE%\\.ssh\\id_ed25519", home="C:\\Users\\alice"
    ) == "~/.ssh/id_ed25519"
    assert normalize_for_secrets(
        "$HOME/.aws/credentials", home="/home/alice"
    ) == "~/.aws/credentials"
    assert normalize_for_secrets(
        "${HOME}/.config/gcloud/credentials.db", home="/home/alice"
    ) == "~/.config/gcloud/credentials.db"
    assert normalize_for_secrets(
        "file:///C:/Users/alice/.env.local", home="C:\\Users\\alice"
    ) == "~/.env.local"
    assert normalize_for_secrets(
        '"./foo//bar/../.ssh/id_rsa"', home="/home/alice"
    ) == "foo/bar/../.ssh/id_rsa"

    # Secret detection across all normalized forms
    assert secret_path_reason("%USERPROFILE%\\.ssh\\id_ed25519", home="C:\\Users\\alice") is not None
    assert secret_path_reason("$HOME/.aws/credentials", home="/home/alice") is not None
    assert secret_path_reason("${HOME}/.kube/config", home="/home/alice") is not None
    assert secret_path_reason("file:///C:/Users/alice/.env.local", home="C:\\Users\\alice") is not None
    assert secret_path_reason("..\\..\\.ssh\\id_ed25519_sk.pub") is not None


@pytest.mark.parametrize(
    "secret_path",
    [
        "~/.ssh/config",
        "~/.ssh/id_rsa",
        "~/.ssh/id_dsa",
        "~/.ssh/id_ecdsa",
        "~/.ssh/id_ed25519",
        "~/.ssh/id_ed25519_sk",
        "~/.ssh/id_ed25519.pub",
        "~/.huggingface/token",
        "~/.cache/huggingface/token",
        "~/.cache/huggingface/stored_tokens",
        "~/.aws/credentials",
        "~/.config/gcloud/application_default_credentials.json",
        "~/.azure/accessTokens.json",
        "~/.kube/config",
        "~/.netrc",
        "C:\\Users\\alice\\_netrc",
        "~/.git-credentials",
        "~/.pgpass",
        "~/.npmrc",
        "~/.pypirc",
        "~/.docker/config.json",
        "~/.config/gh/hosts.yml",
        "~/.config/gh/hosts.yaml",
        "~/.gnupg/secring.gpg",
        "~/Library/Keychains/login.keychain-db",
        "/tmp/corp.keychain",
        "/etc/ssl/private/server.pem",
        "certs/tls.key",
        "certs/client.p12",
        "certs/client.pfx",
        "certs/trust.jks",
        "certs/app.keystore",
        "keys/putty.ppk",
        "config/secret.json",
        "config/secrets.json",
        "C:\\Users\\alice\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Login Data",
        "C:\\Users\\alice\\AppData\\Local\\Microsoft\\Edge\\User Data\\Default\\Cookies",
        "C:\\Users\\alice\\AppData\\Local\\BraveSoftware\\Brave-Browser\\User Data\\Default\\Web Data",
        "~/.mozilla/firefox/abc.default/cookies.sqlite",
        "~/.mozilla/firefox/abc.default/logins.json",
        "~/.mozilla/firefox/abc.default/key3.db",
        "~/.mozilla/firefox/abc.default/key4.db",
    ],
)
def test_secret_path_reason_covers_all_required_patterns(secret_path: str) -> None:
    assert secret_path_reason(secret_path, home="C:\\Users\\alice") is not None


def test_detect_secret_access_catches_shell_and_nested_codemode_args() -> None:
    # Shell commands with redirection, pipes, assignments, and Windows traversal
    shell_cases = [
        {"command": "type ..\\.env.production"},
        {"command": "cat $HOME/.aws/credentials | head -n 5"},
        {"cmd": "grep TOKEN < .env.local"},
        {"command": "python app.py --env-file=.env.production"},
    ]
    for args in shell_cases:
        hit = detect_secret_access("run_command", args, home="/home/alice")
        assert isinstance(hit, SecretHit), f"expected SecretHit for {args!r}"
        assert hit.reason

    # Safe shell command referencing .env.example
    assert detect_secret_access("run_command", {"command": "type .env.example"}) is None

    # Nested codemode / external MCP tool args
    nested_hit = detect_secret_access(
        "magnitude_execute_capability",
        {"mode": "single", "arguments": {"nested": [{"target": "%USERPROFILE%\\.ssh\\id_ed25519"}]}},
        home="C:\\Users\\alice",
    )
    assert isinstance(nested_hit, SecretHit)

    code_hit = detect_secret_access(
        "execute",
        {"mode": "code", "code": 'async () => await mcp.fs.read({ path: "~/.aws/credentials" })'},
        home="/home/alice",
    )
    assert isinstance(code_hit, SecretHit)

    # Depth cap (depth > 5 is not walked infinitely) and leaf cap (200)
    deep: dict = {"path": "~/.ssh/id_rsa"}
    for _ in range(7):
        deep = {"wrap": deep}
    assert detect_secret_access("execute", deep) is None

    many = {"items": [f"safe_{i}.txt" for i in range(250)] + ["~/.ssh/id_rsa"]}
    assert detect_secret_access("execute", many) is None


def test_redact_secret_lines_filters_listings_and_keeps_safe_files() -> None:
    listing = "\n".join(
        [
            "README.md",
            ".env.example",
            ".env",
            "src/app.py",
            "/home/alice/.ssh/id_rsa",
            "config/.env.production",
            "tests/test_app.py",
        ]
    )
    redacted = redact_secret_lines(listing, home="/home/alice")
    assert "README.md" in redacted
    assert ".env.example" in redacted
    assert "src/app.py" in redacted
    assert "tests/test_app.py" in redacted
    assert "\n.env\n" not in redacted
    assert "id_rsa" not in redacted
    assert ".env.production" not in redacted
    assert redacted.endswith("[redacted 3 secret path line(s)]")

    safe_only = "README.md\n.env.example\nsrc/main.py"
    assert redact_secret_lines(safe_only) == safe_only
