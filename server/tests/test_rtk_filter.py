from magnitude_subagent.rtk_filter import RtkFilterError, filter_output, sdk_filter_output, supported_platform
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


def test_sdk_callable_filters_recognized_git_status_and_reports_byte_metrics(monkeypatch):
    from magnitude_subagent import rtk_filter as module
    monkeypatch.setattr(module, "filter_output", lambda output, filter_name: {
        "status": "ok", "filter": filter_name, "output": "branch main\n"
    })

    result = sdk_filter_output("On branch main\n", filter_name="git-status")

    assert result == {
        "status": "filtered",
        "filter": "git-status",
        "output": "branch main\n",
        "input_bytes": len("On branch main\n".encode()),
        "output_bytes": len("branch main\n".encode()),
    }


@pytest.mark.parametrize("output", ["", "permission denied", "fatal: not a git repository", "On branch main\x00"])
def test_sdk_callable_preserves_unrecognized_or_unsafe_output(monkeypatch, output):
    from magnitude_subagent import rtk_filter as module
    monkeypatch.setattr(module, "filter_output", lambda *a, **k: pytest.fail("must not filter"))

    result = sdk_filter_output(output, filter_name="git-status")

    assert result["status"] == "unchanged"
    assert result["output"] == output
    assert result["reason"] == "unrecognized_output"
    assert result["input_bytes"] == len(output.encode())
    assert result["output_bytes"] == result["input_bytes"]


def test_sdk_callable_preserves_sdk_errors_and_error_payload(monkeypatch):
    from magnitude_subagent import rtk_filter as module
    error = {"message": "tool failed"}
    monkeypatch.setattr(module, "filter_output", lambda *a, **k: pytest.fail("must not filter"))

    result = sdk_filter_output("On branch main\n", filter_name="git-status", error=error)

    assert result["status"] == "unchanged"
    assert result["reason"] == "tool_error"
    assert result["output"] == "On branch main\n"
    assert result["error"] is error


def test_sdk_callable_preserves_original_when_filter_raises(monkeypatch):
    from magnitude_subagent import rtk_filter as module
    original = "On branch main\n"
    monkeypatch.setattr(module, "filter_output", lambda *a, **k: (_ for _ in ()).throw(RtkFilterError("unavailable", "offline")))

    result = sdk_filter_output(original, filter_name="git-status")

    assert result["status"] == "unchanged"
    assert result["reason"] == "filter_unavailable_or_failed"
    assert result["output"] == original
    assert result["input_bytes"] == result["output_bytes"]


def test_sdk_callable_preserves_original_if_filter_drops_status_or_diagnostics(monkeypatch):
    from magnitude_subagent import rtk_filter as module

    original = "On branch main\n\tmodified: app.py\nfatal: incomplete scan\n"
    monkeypatch.setattr(module, "filter_output", lambda output, filter_name: {
        "status": "ok", "filter": filter_name, "output": "branch main\n",
    })
    result = sdk_filter_output(original, filter_name="git-status")
    assert result["status"] == "unchanged"
    assert result["output"] == original
