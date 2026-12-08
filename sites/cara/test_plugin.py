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


def test_cara_login_and_post_mock(tmp_path: Path):
    registry = PluginRegistry(STUDIO_ROOT / "sites")
    plugin = registry.get("cara")
    assert plugin is not None

    img = tmp_path / "loop.gif"
    Image.new("RGB", (32, 32), (200, 100, 50)).save(img, format="GIF")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/settings":
            return httpx.Response(200, text="ok")
        if request.url.path == "/api/posts":
            return httpx.Response(201, json={"id": "p_1"})
        if request.url.path == "/api/s3-upload":
            return httpx.Response(200, json={"url": "https://s3.example.com/put", "mediaId": "m_1"})
        if request.url.host == "s3.example.com":
            return httpx.Response(204)
        if request.url.path == "/api/posts/p_1/media":
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/api/posts/p_1/publish":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    async def run():
        # 1. cookie_api
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            ctx = plugin.build_ctx(http=http)
            creds = {"driver": "cookie_api", "cookies": [{"name": "sid", "value": "xyz"}]}
            res = await plugin.post(
                creds,
                {"images": [], "video_mp4": None, "gif": img},
                {"title": "T", "caption": "Hello", "tags": ["art"]},
                dry_run=False,
                ctx=ctx,
            )
            assert res["url"] == "https://cara.app/post/p_1"

        # 2. ext_browser
        bridge = ExtensionBridge()
        ws = _DummyWS(bridge)
        await bridge.connect(ws)
        async with httpx.AsyncClient() as http:
            ctx = plugin.build_ctx(http=http, ext=bridge)
            res_ext = await plugin.post(
                {"driver": "ext_browser"},
                {"images": [], "video_mp4": None, "gif": img},
                {"job_id": "j1", "title": "T", "caption": "Hello", "tags": ["art"], "site_options": {"auto_submit": False}},
                dry_run=False,
                ctx=ctx,
            )
            assert res_ext["success"] is True
            assert ws.sent[0]["action"] == "run_filler_recipe"
            assert "cara.app/home" in ws.sent[0]["payload"]["recipe"]["url"]

    asyncio.run(run())
