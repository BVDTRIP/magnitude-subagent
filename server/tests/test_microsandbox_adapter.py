import hashlib
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent import microsandbox_adapter, integrations
from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient
from test_mcp_server import _extract_payload


async def test_probe_unconfigured_does_not_contact_model(tmp_path, monkeypatch):
    monkeypatch.delenv("MAGNITUDE_MICROSANDBOX_ROOT", raising=False)
    client = MagnitudeClient()
    client.resolve_model = AsyncMock(side_effect=AssertionError("no discovery"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_microsandbox_probe", {}))
    assert result["error"] == "microsandbox_unavailable"
    client.resolve_model.assert_not_awaited()


async def test_probe_reports_only_verified_worker_result(tmp_path, monkeypatch):
    root, python = tmp_path, tmp_path / "python"
    monkeypatch.setattr(microsandbox_adapter, "configured_runtime", lambda: (root, python))
    worker = AsyncMock(return_value=b'{"status":"ok","checks":["guest_linux","no_host_environment","scratch_ephemeral","deny_all_network_policy_configured"]}')
    monkeypatch.setattr(microsandbox_adapter, "run_worker", worker)
    client = MagnitudeClient()
    client.resolve_model = AsyncMock(side_effect=AssertionError("no discovery"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_microsandbox_probe", {}))
    assert result["status"] == "completed"
    assert result["model"] == "fixed-isolation-probe"
    assert result["sandbox_active"] is False
    assert "network enforcement not verified" in result["text"]
    assert worker.await_args.args[1].name == "microsandbox_worker.py"
    assert worker.await_args.args[2] == b"{}"
    client.resolve_model.assert_not_awaited()


async def test_probe_rejects_missing_check(tmp_path, monkeypatch):
    monkeypatch.setattr(microsandbox_adapter, "run_worker", AsyncMock(return_value=b'{"status":"ok","checks":[]}'))
    with pytest.raises(RuntimeError, match="result_validation"):
        await microsandbox_adapter.run_microsandbox_probe(tmp_path, tmp_path / "python")


def test_inventory_configured_probe_is_not_live_health(tmp_path, monkeypatch):
    monkeypatch.setattr(microsandbox_adapter, "configured_runtime", lambda: (tmp_path, tmp_path / "python"))
    item = next(i for i in integrations.integration_inventory() if i["id"] == "microsandbox")
    assert item["state"] == "present"
    assert item["installed_versions"] == {}
    assert "probe" in item["scope"].lower()
    assert "not" in item["limit"].lower()


def test_lockfile_validation_handles_crlf(tmp_path, monkeypatch):
    import os

    root = tmp_path / "msb"
    python = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"")
    (root / "fixture-image.txt").write_text(microsandbox_adapter.IMAGE, encoding="utf-8")
    lock = root / "requirements.lock"
    lock.write_bytes(
        b"microsandbox==0.8.4 \\\r\n"
        b"    --hash=sha256:abc\r\n"
        b"microsandbox-core==0.8.4 \\\r\n"
        b"    --hash=sha256:def\r\n"
    )
    manifest_key = hashlib.sha256(microsandbox_adapter.IMAGE.encode("utf-8")).hexdigest()
    manifest_file = root / "runtime" / "cache" / "manifests" / f"{manifest_key}.json"
    manifest_file.parent.mkdir(parents=True)
    manifest_file.write_text(
        json.dumps({
            "manifest_digest": microsandbox_adapter.MANIFEST_DIGEST,
            "layers": [microsandbox_adapter.LAYER_DIGEST],
        }),
        encoding="utf-8",
    )
    layer_file = root / "runtime" / "cache" / "layers" / f"{microsandbox_adapter.LAYER_DIGEST.replace(':', '_')}.erofs"
    layer_file.parent.mkdir(parents=True)
    layer_file.write_bytes(b"")

    orig_read_text = Path.read_text

    def raw_crlf_read_text(self: Path, *args, **kwargs) -> str:
        if self == lock.resolve():
            return self.read_bytes().decode("utf-8")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", raw_crlf_read_text)
    monkeypatch.setenv("MAGNITUDE_MICROSANDBOX_ROOT", str(root))

    resolved_root, resolved_python = microsandbox_adapter.configured_runtime()
    assert resolved_root == root.resolve()
    assert resolved_python == python.resolve()
