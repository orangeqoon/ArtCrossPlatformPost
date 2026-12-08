import json
import os
from typing import Any, Dict, List, Optional


def generate_site_captions(
    interview_data: Dict[str, Any],
    manifests: List[Dict[str, Any]],
    api_key: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    登録済みプラグインの manifest.captionSpec から 100% 動的にキャプションを生成する。
    サイト固有の名前や文面をハードコードしない（0プラグイン時は空辞書を返す）。
    """
    if not manifests:
        return {}

    title = (interview_data.get("title") or "").strip() or "無題"
    work_type = interview_data.get("work_type", "original")
    character = (interview_data.get("character") or "").strip()
    tools = (interview_data.get("tools") or "").strip() or "Digital"
    highlights = (interview_data.get("highlights") or "").strip()
    links = (interview_data.get("links") or "").strip()
    is_r18 = bool(interview_data.get("is_r18", False))

    gemini_key = api_key or os.getenv("GEMINI_API_KEY")
    if gemini_key:
        try:
            from google import genai

            client = genai.Client(api_key=gemini_key)
            schema_lines = []
            for m in manifests:
                sid = m["id"]
                spec = m.get("captionSpec") or {}
                hint = spec.get("hint") or m.get("captionHint") or f"{m.get('name', sid)}用の説明文とタグ"
                schema_lines.append(
                    f'  "{sid}": {{"title": "タイトル", "caption": "{hint}", "tags": ["tag1", "tag2"]}}'
                )
            schema_str = "{\n" + ",\n".join(schema_lines) + "\n}"
            prompt = f"""
あなたはデジタルアーティスト・アニメーターのSNS広報アシスタントです。
以下の作品情報を元に、各プラットフォーム向けのタイトル・説明文・タグをJSONのみで出力してください（markdown引用符不要）。

【作品情報】
- タイトル: {title}
- 区分: {"オリジナル" if work_type == "original" else f"二次創作 ({character})"}
- 使用ツール: {tools}
- 見どころ: {highlights}
- 誘導リンク: {links}
- 年齢制限: {"R-18" if is_r18 else "全年齢"}

出力形式:
{schema_str}
""".strip()
            response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            text = (response.text or "").strip()
            if text.startswith("```json"):
                text = text[7:]
            elif text.startswith("```"):
                text = text[3:]
            if text.endswith("```"):
                text = text[:-3]
            parsed = json.loads(text.strip())
            if isinstance(parsed, dict):
                return parsed
        except Exception as e:
            print(f"[AI] Gemini generation failed, falling back to template: {e}")

    # ルールベースの完全動的フォールバック
    base_tags = ["animation", "digitalart"]
    if work_type == "original":
        base_tags.append("original")
    elif character:
        base_tags.append(character)

    parts = [title]
    if highlights:
        parts.append(highlights)
    if tools:
        parts.append(f"Tools: {tools}")
    if links:
        parts.append(links)
    base_caption = "\n".join(parts)

    result: Dict[str, Dict[str, Any]] = {}
    for m in manifests:
        sid = m["id"]
        spec = m.get("captionSpec") or {}
        max_title = int(spec.get("maxTitle", 100))
        max_caption = int(spec.get("maxCaption", 1000))
        default_tags = list(spec.get("defaultTags") or base_tags)
        if is_r18 and spec.get("includeR18Tag") and "R-18" not in default_tags:
            default_tags.append("R-18")
        result[sid] = {
            "title": title[:max_title],
            "caption": base_caption[:max_caption],
            "tags": default_tags,
        }
    return result
