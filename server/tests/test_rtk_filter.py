from magnitude_subagent.rtk_filter import RtkFilterError, filter_output, supported_platform
import pytest


def test_filters_complete_git_status_using_pinned_binary():
    if not supported_platform():
        with pytest.raises(RtkFilterError, match="Windows x64") as error:
            filter_output("On branch main\n", "git-status")
        assert error.value.code == "unavailable"
        return
    result = filter_output("On branch main\n", "git-status")
    assert result["status"] == "ok"
    assert result["filter"] == "git-status"
    assert isinstance(result["output"], str)
    assert result["output"].strip() == "On branch main"


def test_unknown_filter_rejected_without_falling_back():
    with pytest.raises(RtkFilterError) as error:
        filter_output("original", "shell")
    assert error.value.code == "invalid_filter"


def test_non_utf8_text_rejected():
    with pytest.raises(RtkFilterError) as error:
        filter_output("\ud800", "git-status")
    assert error.value.code == "invalid_input"


def test_input_bound_is_checked_before_launch():
    with pytest.raises(RtkFilterError) as error:
        filter_output("x" * (64 * 1024 + 1), "git-status")
    assert error.value.code == "limit_exceeded"


def test_bad_provenance_never_launches(tmp_path, monkeypatch):
    import magnitude_subagent.rtk_filter as module
    monkeypatch.setattr(module, "_binary", lambda: (tmp_path / "not-rtk.exe", tmp_path))
    with pytest.raises(RtkFilterError) as error:
        filter_output("On branch main\n", "git-status")
    assert error.value.code == "unavailable"


def test_unsupported_platform_never_launches(monkeypatch):
    from magnitude_subagent import rtk_filter as module
    monkeypatch.setattr(module, "supported_platform", lambda: False)
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: pytest.fail("unexpected launch"))
    with pytest.raises(RtkFilterError, match="Windows x64"):
        filter_output("On branch main", "git-status")
