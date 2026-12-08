import io
import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple
from PIL import Image


def get_media_info(input_path: Path) -> Dict[str, Any]:
    """ffprobe を用いて動画の尺、解像度、fpsを取得する。"""
    cmd = [
        "ffprobe",
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(input_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)

    video_stream = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
        None,
    )
    if not video_stream:
        raise ValueError("動画ストリームが見つかりません。")

    duration = float(data.get("format", {}).get("duration", video_stream.get("duration", 0)))
    width = int(video_stream.get("width", 0))
    height = int(video_stream.get("height", 0))

    fps_parts = video_stream.get("r_frame_rate", "30/1").split("/")
    if len(fps_parts) == 2 and float(fps_parts[1]) != 0:
        fps = float(fps_parts[0]) / float(fps_parts[1])
    else:
        fps = 30.0

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": fps,
        "size_bytes": input_path.stat().st_size,
    }


def convert_to_frame_sequence(
    input_path: Path,
    output_dir: Path,
    max_frames: int = 150,
    max_total_bytes: int = 31_457_280,
    default_fps: int = 12,
    max_dim: int = 1280,
    fallback_dim: int = 800,
) -> Dict[str, Any]:
    """動画を連番PNGへ抽出する（枚数・容量上限に収まるようFPSと解像度を自動調整）。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    info = get_media_info(input_path)
    duration = max(info["duration"], 0.1)

    target_fps = max(1, round(min(default_fps, max_frames / duration), 2))
    delay_ms = int(round(1000.0 / target_fps))

    def _extract(dim: int) -> List[Path]:
        for f in output_dir.glob("frame_*.png"):
            f.unlink()
        scale_vf = f"scale='if(gt(iw,ih),min(iw,{dim}),-2)':'if(gt(iw,ih),-2,min(ih,{dim}))'"
        cmd = [
            "ffmpeg", "-y",
            "-i", str(input_path),
            "-vf", f"fps={target_fps},{scale_vf}",
            str(output_dir / "frame_%04d.png"),
        ]
        subprocess.run(cmd, capture_output=True, check=True)
        return sorted(output_dir.glob("frame_*.png"))

    frames = _extract(max_dim)
    total_bytes = sum(f.stat().st_size for f in frames)
    if total_bytes > max_total_bytes:
        frames = _extract(fallback_dim)
        total_bytes = sum(f.stat().st_size for f in frames)
    if total_bytes > max_total_bytes:
        frames = _extract(600)
        total_bytes = sum(f.stat().st_size for f in frames)

    return {
        "frames": frames,
        "frame_count": len(frames),
        "delay_ms": delay_ms,
        "target_fps": target_fps,
        "total_size_bytes": total_bytes,
        "total_size_mb": round(total_bytes / (1024 * 1024), 2),
        "sample_frame": frames[0] if frames else None,
    }


def convert_to_loop_gif(
    input_path: Path,
    output_file: Path,
    max_dim: int = 640,
    fps: int = 12,
) -> Dict[str, Any]:
    """2-pass palette 方式で高品質ループGIFを生成する。"""
    output_file.parent.mkdir(parents=True, exist_ok=True)
    palette_path = output_file.parent / "palette.png"

    scale_vf = f"scale='if(gt(iw,ih),min(iw,{max_dim}),-2)':'if(gt(iw,ih),-2,min(ih,{max_dim}))'"
    fps_vf = f"fps={fps}"

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(input_path),
            "-vf", f"{fps_vf},{scale_vf},palettegen=stats_mode=diff",
            str(palette_path),
        ],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(input_path),
            "-i", str(palette_path),
            "-lavfi", f"{fps_vf},{scale_vf} [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=3",
            str(output_file),
        ],
        capture_output=True,
        check=True,
    )
    if palette_path.exists():
        palette_path.unlink()

    size_bytes = output_file.stat().st_size
    return {
        "output_file": output_file,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
    }


def convert_to_web_mp4(input_path: Path, output_file: Path) -> Dict[str, Any]:
    """Web最適化MP4 (H.264/AAC/faststart) を生成する。"""
    output_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(input_path),
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(output_file),
        ],
        capture_output=True,
        check=True,
    )
    size_bytes = output_file.stat().st_size
    return {
        "output_file": output_file,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
    }


def compress_image_bytes(
    path: Path,
    max_bytes: int = 950_000,
    max_dim: int = 2000,
) -> Tuple[bytes, str, Tuple[int, int]]:
    """画像を上限バイト数以内に収めたバイト列・MIME・(幅,高さ)を返す。"""
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        size = im.size
        fmt = (im.format or "").upper()
        animated = getattr(im, "is_animated", False)
        if len(raw) <= max_bytes and fmt in ("JPEG", "PNG") and not animated:
            return raw, "image/jpeg" if fmt == "JPEG" else "image/png", size

        im.seek(0)
        img = im.convert("RGBA") if im.mode in ("P", "LA", "RGBA") else im.convert("RGB")
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg

    quality = 90
    cur_dim = max_dim
    while True:
        work = img
        if max(work.size) > cur_dim:
            ratio = cur_dim / max(work.size)
            work = work.resize(
                (max(1, int(work.width * ratio)), max(1, int(work.height * ratio))),
                Image.LANCZOS,
            )
        buf = io.BytesIO()
        work.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data, "image/jpeg", work.size
        if quality > 60:
            quality -= 10
        elif cur_dim > 600:
            cur_dim = int(cur_dim * 0.8)
        else:
            raise ValueError(f"画像を {max_bytes} bytes 以下に圧縮できませんでした: {path.name}")
