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


def test_pinterest_both_drivers(tmp_path: Path):
    registry = PluginRegistry(STUDIO_ROOT / "sites")
    pin = registry.get("pinterest")
    assert pin is not None

    img = tmp_path / "art.png"
    Image.new("RGB", (64, 64), (255, 80, 80)).save(img)
    mp4 = tmp_path / "anim.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v5/boards":
            return httpx.Response(200, json={"items": [{"id": "b1", "name": "My Art"}]})
        if request.url.path == "/v5/media":
            return httpx.Response(201, json={"media_id": "m1", "upload_url": "https://s3.example.com/u", "upload_parameters": {}})
        if request.url.host == "s3.example.com":
            return httpx.Response(204)
        if request.url.path == "/v5/media/m1":
            return httpx.Response(200, json={"status": "succeeded"})
        if request.url.path == "/v5/pins":
            return httpx.Response(201, json={"id": "pin_999"})
        return httpx.Response(404)

    async def run():
        # 1. official_api
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            ctx = pin.build_ctx(http=http)
            creds = {"access_token": "pina_dummy"}
            meta = {"title": "T", "caption": "C", "tags": ["art"], "site_options": {"board_id": "b1"}}
            assert await pin.get_options(creds, "list_boards", ctx) == [{"value": "b1", "label": "My Art"}]
            res_img = await pin.post(creds, {"images": [img], "video_mp4": None, "gif": None}, meta, False, ctx)
            assert res_img["pin_id"] == "pin_999"
            res_vid = await pin.post(creds, {"images": [], "video_mp4": mp4, "gif": None}, meta, False, ctx)
            assert res_vid["pin_id"] == "pin_999"

        # 2. ext_browser (run_filler_recipe + filler.json)
        bridge = ExtensionBridge()
        ws = _DummyWS(bridge)
        await bridge.connect(ws)
        async with httpx.AsyncClient() as http:
            ctx = pin.build_ctx(http=http, ext=bridge)
            res_ext = await pin.post(
                {"driver": "ext_browser"},
                {"images": [], "video_mp4": mp4, "gif": None},
                {"job_id": "j1", "title": "T", "caption": "C", "tags": [], "site_options": {"auto_submit": False}},
                False,
                ctx,
            )
            assert res_ext["success"] is True
            assert ws.sent[0]["action"] == "run_filler_recipe"
            assert "pinterest.com/pin-creation-tool" in ws.sent[0]["payload"]["recipe"]["url"]

    asyncio.run(run())
