import asyncio
import json
import tempfile
from pathlib import Path

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server


async def call(server, tool, args):
    result = await server.call_tool(tool, args)
    data = result[1] if isinstance(result, tuple) else result.structured_content
    assert data["status"] in {"ok", "completed"}, data
    return data


async def main():
    with tempfile.TemporaryDirectory(prefix="magnitude-persona-live-") as root:
        store = SessionStore(Path(root))
        server = create_server(session_store=store)
        original = "For every request, respond with exactly AMBER_LANTERN and no other text."
        saved = await call(server, "magnitude_save_persona", {"name": "Live persona proof", "instructions": original})
        persona_id = saved["persona"]["id"]
        first = await call(server, "magnitude_invoke_subagent", {
            "prompt": "Please greet me.", "mode": "chat", "persona_id": persona_id, "wait_seconds": 50,
        })
        cid = first["conversation_id"]
        assert store.load_metadata(cid)["system_instructions"] == original
        await call(server, "magnitude_save_persona", {
            "persona_id": persona_id, "name": "Live persona proof",
            "instructions": "Reply only with SILVER_COMET.",
        })
        await call(server, "magnitude_delete_persona", {"persona_id": persona_id})
        restarted = create_server(session_store=SessionStore(Path(root)))
        second = await call(restarted, "magnitude_send_message", {
            "conversation_id": cid, "message": "Please say goodbye.", "wait_seconds": 50,
        })
        assert first["text"].strip() == second["text"].strip() == "AMBER_LANTERN", (first["text"], second["text"])
        assert second["conversation_id"] == cid
        assert len(store.load_transcript(cid)) == 2
        print(json.dumps({"result": "pass", "model": first["model"], "new": first["text"],
                          "resumed": second["text"], "turns": len(store.load_transcript(cid))}))


if __name__ == "__main__":
    asyncio.run(main())
