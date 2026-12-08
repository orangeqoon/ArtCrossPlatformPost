import asyncio
from pathlib import Path
import httpx
from PIL import Image

from core.registry import PluginRegistry

STUDIO_ROOT = Path(__file__).resolve().parents[2]


def test_pixiv_cookie_parse_and_dry_run(tmp_path: Path):
    registry = PluginRegistry(STUDIO_ROOT / "sites")
    plugin = registry.get("pixiv")
    assert plugin is not None

    img = tmp_path / "art.png"
    Image.new("RGB", (32, 32), (10, 20, 30)).save(img)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/illustration/create":
            return httpx.Response(200, text='<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"token":"tok_abc"}}}</script>')
        if request.url.path == "/ajax/work/create/illustration/init":
            return httpx.Response(200, json={"body": {"showCaptcha": False}})
        return httpx.Response(404)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            ctx = plugin.build_ctx(http=http)
            saved = await plugin.save_auth({}, {"cookie_data": "99999999_abcdef12345"}, ctx)
            assert saved["cookies"][0]["name"] == "PHPSESSID"
            res = await plugin.post(
                saved,
                {"images": [img], "video_mp4": None, "gif": None},
                {"title": "Test", "caption": "Cap", "tags": ["art"], "site_options": {}},
                dry_run=True,
                ctx=ctx,
            )
            assert res["dry_run"] is True and res["success"] is True

    asyncio.run(run())
