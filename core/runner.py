import asyncio
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional
import httpx

from core.converter import convert_to_loop_gif
from core.credentials import CredentialsStore
from core.plugin_spec import SitePlugin


def ensure_media_for_plugins(
    job: Dict[str, Any],
    plugins: List[SitePlugin],
    static_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    選択されたプラグイン群が必要とするメディア形式を確認し、
    GIF が必要な場合のみオンデマンドで 2-Pass GIF を生成してキャッシュする。
    """
    images = [Path(p) for p in job.get("images") or []]
    video_mp4 = Path(job["input_file"]) if job.get("input_file") else None
    gif_info = job.get("converted", {}).get("gif")
    gif_path = Path(gif_info["file_path"]) if gif_info and gif_info.get("file_path") else None

    gif_plugins = [
        p for p in plugins
        if "gif" in (p.manifest.get("media", {}).get("accepts") or [])
        and "video_mp4" not in (p.manifest.get("media", {}).get("accepts") or [])
    ]

    if gif_plugins and video_mp4 and video_mp4.exists() and (not gif_path or not gif_path.exists()):
        media_cfg = gif_plugins[0].manifest.get("media", {})
        max_dim = int(media_cfg.get("gifMaxDim", 640))
        fps = int(media_cfg.get("gifFps", 12))
        job_dir = Path(job["job_dir"])
        out_gif = job_dir / "artwork_loop.gif"
        gif_result = convert_to_loop_gif(video_mp4, out_gif, max_dim=max_dim, fps=fps)
        job.setdefault("converted", {})["gif"] = {
            "file_path": str(out_gif),
            "size_mb": gif_result["size_mb"],
        }
        if static_dir is not None:
            static_dir.mkdir(parents=True, exist_ok=True)
            sample_name = f"sample_{job['job_id']}.gif"
            shutil.copy(out_gif, static_dir / sample_name)
            job["converted"]["gif"]["sample_url"] = f"/static/{sample_name}"
        gif_path = out_gif

    return {
        "images": images,
        "video_mp4": video_mp4 if video_mp4 and video_mp4.exists() else None,
        "gif": gif_path if gif_path and gif_path.exists() else None,
    }


async def run_fanout_post(
    plugins: List[SitePlugin],
    creds_store: CredentialsStore,
    media_bundle: Dict[str, Any],
    meta: Dict[str, Any],
    dry_run: bool,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    ext_bridge: Optional[Any] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    丸スト式 Safe-Runner 障害隔離:
    複数サイトへ並列投稿を実行し、1サイトのタイムアウトやエラーで他サイトを止めない。
    """

    async def _run_one(plugin: SitePlugin) -> Dict[str, Any]:
        site_id = plugin.site_id
        timeout_ms = plugin.manifest.get("timeouts", {}).get("postMs", 120000)
        timeout_sec = max(1.0, float(timeout_ms) / 1000.0)
        creds = creds_store.get_site(site_id)

        try:
            client_kwargs: Dict[str, Any] = {"timeout": timeout_sec}
            if transport is not None:
                client_kwargs["transport"] = transport
            async with httpx.AsyncClient(**client_kwargs) as http:
                ctx = plugin.build_ctx(http=http, ext=ext_bridge)
                res = await asyncio.wait_for(
                    plugin.post(
                        creds=creds,
                        media_bundle=media_bundle,
                        meta=meta,
                        dry_run=dry_run,
                        ctx=ctx,
                    ),
                    timeout=timeout_sec,
                )
            if isinstance(res, dict) and isinstance(res.get("updated_creds"), dict):
                creds_store.set_site(site_id, res.pop("updated_creds"))
            return {"success": True, "site": site_id, "result": res}
        except asyncio.TimeoutError:
            return {
                "success": False,
                "site": site_id,
                "error": f"{plugin.name} の処理がタイムアウトしました ({timeout_sec:.0f}秒)",
            }
        except Exception as e:
            return {"success": False, "site": site_id, "error": str(e)}

    results_list = await asyncio.gather(*[_run_one(p) for p in plugins])
    return {item["site"]: item for item in results_list}
