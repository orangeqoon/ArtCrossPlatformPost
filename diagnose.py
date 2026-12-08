"""
CrossPost Studio - 汎用CLI診断スクリプト（サイト名ハードコード無し）
"""
import asyncio
import sys
from pathlib import Path
import httpx

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from config import BASE_DIR
from core.credentials import CredentialsStore
from core.registry import PluginRegistry


async def main() -> None:
    print("=" * 60)
    print(" CrossPost Studio Diagnostic Report")
    print("=" * 60)

    store = CredentialsStore()
    registry = PluginRegistry(BASE_DIR / "sites")
    print(f"\n[Credentials Store] {store.file_path}")
    print(f"[Plugins Loaded]    {len(registry.all())} sites")

    async with httpx.AsyncClient(timeout=15.0) as http:
        for manifest in registry.list_manifests():
            sid = manifest["id"]
            plugin = registry.get(sid)
            if not plugin:
                continue
            creds = store.get_site(sid)
            ctx = plugin.build_ctx(http=http)
            needs = plugin.login_needs(creds, ctx)
            driver = plugin.get_active_driver(creds)
            print(f"\n[{plugin.name} ({sid})] driver={driver}")
            print(f"  needs: {needs}")
            if needs.get("ready"):
                health = await plugin.healthcheck(creds, ctx)
                print(f"  health: {health}")

    print("\n" + "=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
