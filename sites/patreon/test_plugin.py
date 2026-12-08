import asyncio
import json
from pathlib import Path
import httpx
from PIL import Image

from core.ext_bridge import ExtensionBridge
from core.registry import PluginRegistry

STUDIO_ROOT = Path(__file__).resolve().parents[2]


class _DummyWS:
    def __init__(self, bridge: ExtensionBridge):
        self.bridge = bridge
        self.sent = []

    async def accept(self):
        pass

    async def send_json(self, data: dict):
        self.sent.append(data)
        if data.get("type") == "command":
            await self.bridge.handle_message(json.dumps({
                "type": "response",
                "request_id": data["request_id"],
                "ok": True,
                "data": {"status": "filled_waiting_user", "message": "ok"},
            }))


def test_patreon_dry_run_and_ext_mock(tmp_path: Path):
    registry = PluginRegistry(STUDIO_ROOT / "sites")
    plugin = registry.get("patreon")
    assert plugin is not None

    img = tmp_path / "art.png"
    Image.new("RGB", (32, 32), (100, 120, 200)).save(img, format="PNG")

    async def run():
        bridge = ExtensionBridge()
        ws = _DummyWS(bridge)
        await bridge.connect(ws)
        async with httpx.AsyncClient() as http:
            ctx = plugin.build_ctx(http=http, ext=bridge)
            dry = await plugin.post(
                {"driver": "ext_browser"},
                {"images": [img], "video_mp4": None, "gif": None},
                {"job_id": "j1", "title": "My Art", "caption": "Hello", "tags": ["art"], "site_options": {}},
                dry_run=True,
                ctx=ctx,
            )
            assert dry["success"] is True and dry["dry_run"] is True
            assert "Public" in dry["message"]

            res = await plugin.post(
                {"driver": "ext_browser"},
                {"images": [img], "video_mp4": None, "gif": None},
                {"job_id": "j1", "title": "My Art", "caption": "Hello", "tags": ["art"], "site_options": {"auto_submit": False}},
                dry_run=False,
                ctx=ctx,
            )
            assert res["success"] is True
            assert ws.sent[0]["action"] == "run_filler_recipe"
            payload = ws.sent[0]["payload"]
            assert "patreon.com/posts/new" in payload["recipe"]["url"]
            assert payload["fields"]["title"] == "My Art"
            assert payload["fields"]["audience"] == "Public"

    asyncio.run(run())
