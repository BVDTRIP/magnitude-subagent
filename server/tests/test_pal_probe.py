import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("pal_probe", Path(__file__).parents[1] / "scripts" / "pal_probe.py")
assert spec and spec.loader
pal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pal)


def test_probe_environment_never_inherits_provider_credentials(tmp_path, monkeypatch):
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "HTTP_PROXY", "CUSTOM_API_KEY"):
        monkeypatch.setenv(name, "private-fixture")
    env = pal._environment(tmp_path)
    assert not any(name in env for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "HTTP_PROXY"))
    assert env["CUSTOM_API_KEY"] == ""
    assert env["CUSTOM_API_URL"] == "http://127.0.0.1:1/v1"
    assert env["HOME"] == str(tmp_path)
    assert not set(env["DISABLED_TOOLS"].split(",")) & pal.ALLOWED_TOOLS
    assert "clink" in env["DISABLED_TOOLS"].split(",")


@pytest.mark.parametrize("failure", ["origin", "commit", "dirty", "dotenv"])
def test_source_gate_rejects_nonpinned_or_modified_checkout(tmp_path, monkeypatch, failure):
    (tmp_path / "server.py").touch()
    if failure == "dotenv":
        (tmp_path / ".env").touch()

    def git(source, *args):
        if args == ("remote", "get-url", "origin"):
            return "https://example.invalid/repo.git" if failure == "origin" else pal.SOURCE_URL
        if args == ("rev-parse", "HEAD"):
            return "wrong" if failure == "commit" else pal.SOURCE_COMMIT
        if args[0] == "status":
            return " M server.py" if failure == "dirty" else ""
        pytest.fail("unexpected git invocation")

    monkeypatch.setattr(pal, "_git", git)
    with pytest.raises(ValueError):
        pal.verify_source(tmp_path)
