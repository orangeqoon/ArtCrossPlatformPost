import asyncio
from pathlib import Path
import httpx
from PIL import Image

from core.registry import PluginRegistry

STUDIO_ROOT = Path(__file__).resolve().parents[2]


def test_bluesky_post_mock(tmp_path: Path):
    registry = PluginRegistry(STUDIO_ROOT / "sites")
    plugin = registry.get("bluesky")
    assert plugin is not None

    img = tmp_path / "pic.png"
    Image.new("RGB", (64, 64), (50, 150, 250)).save(img)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.server.createSession":
            return httpx.Response(200, json={"did": "did:plc:123", "accessJwt": "jwt", "handle": "u.bsky.social"})
        if request.url.path == "/xrpc/com.atproto.repo.uploadBlob":
            return httpx.Response(200, json={"blob": {"$type": "blob", "size": 10}})
        if request.url.path == "/xrpc/com.atproto.repo.createRecord":
            return httpx.Response(200, json={"uri": "at://did:plc:123/app.bsky.feed.post/abc"})
        return httpx.Response(404)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            ctx = plugin.build_ctx(http=http)
            res = await plugin.post(
                {"handle": "u.bsky.social", "app_password": "pw"},
                {"images": [img], "video_mp4": None, "gif": None},
                {"title": "Alt", "caption": "Hello", "tags": ["art"]},
                dry_run=False,
                ctx=ctx,
            )
            assert "bsky.app/profile/u.bsky.social/post/abc" in res["url"]

    asyncio.run(run())
