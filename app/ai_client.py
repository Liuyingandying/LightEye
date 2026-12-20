"""Real AI requirement parsing over the configured OpenAI-compatible provider.

Uses the existing Provider settings (endpoint/model/key from SettingsStore /
secure storage). Never reads keys from other projects; never logs the key.

On any failure the caller falls back to rule-based extraction — the frontend
labels the result source either way, so a failure can never be presented as
"已由 AI 完成".
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

SYSTEM_PROMPT = """你是光学设计需求解析器。把用户的中文/英文需求文本解析为 JSON。
只输出 JSON，不要解释。字段定义（缺失的键省略，不要编造数值）：
- system_type: "望远镜"|"显微物镜"|"内窥镜物镜"|"照相物镜"|"成像物镜"|"其他"
- conjugate: "infinite"|"finite"|"afocal"
- application: 应用场景（字符串，如"观察月球环形山"/"观察胃壁"）
- efl_mm: 有效焦距（数字, mm）
- f_number: F数（数字）；epd_mm: 入瞳直径（数字, mm）
- na: 数值孔径（数字）
- magnification: 放大率（数字；望远镜取正值，显微物镜取负值如 -100）
- field_mode: "full"|"half"；field_deg: 视场角（数字, 度，按 field_mode 语义）
- object_height_mm: 物高（数字, mm，有限共轭时）
- image_height_mm: 像高（数字, mm）
- wavelengths_nm: [数字...]；band: 波段描述（字符串）
- sensor: 探测器描述（字符串）
- sensor_width_mm / sensor_height_mm / sensor_diagonal_mm: 靶面尺寸（数字, mm）
  注意：题目给出的 CCD/CMOS 靶面尺寸是像面探测器尺寸，不是物方视场，也不是口径。
- pixel_pitch_um: 像元尺寸（数字, µm）
- working_distance_mm: 工作距离（数字, mm）
- object_distance_mm / image_distance_mm: 物距/像距（数字, mm，有限共轭时）
- immersion: "dry"|"oil"|"water"|""
- glass_constraint: 玻璃约束（字符串）；stop_position: 光阑位置（字符串）
- max_diameter_mm: 最大外径（数字, mm）；track_max_mm: 总长上限（数字, mm）
- element_count_max: 片数上限（整数）
- mtf_freq_lp_mm: MTF 频率（数字, lp/mm)；mtf_min: MTF 下限（数字）
- distortion_max_pct: 畸变上限（数字, %）
- spot_rms_max_um: RMS Spot 上限（数字, µm）
- relative_illumination_min_pct: 相对照度下限（数字, %）
- hard_constraints: [字符串...]（用户明确的硬性约束）
- assumptions: [字符串...]（你做出的假设）
- pending: [字符串...]（需要向用户确认的问题）
数值一律用数字类型，不要带单位字符串。"""


def _endpoint_url(endpoint: str) -> str:
    endpoint = (endpoint or "").strip().rstrip("/")
    if not endpoint:
        raise ValueError("AI endpoint 未配置")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    return endpoint


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError("响应中没有 JSON 对象")
    return json.loads(m.group(0))


def parse_requirement_ai(provider: str, model: str, endpoint: str, api_key: str,
                         text: str, timeout: float = 30.0) -> dict:
    """Call the provider and return the parsed requirement dict.

    Raises ValueError/urllib.error with a safe message (never containing the
    key) so the caller can show the failure reason and fall back to rules.
    """
    if not api_key:
        raise ValueError("API Key 未配置")
    if not model:
        raise ValueError("模型名称未配置")
    url = _endpoint_url(endpoint)
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text[:4000]},
        ],
        "temperature": 0.1,
        "max_tokens": 1800,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise ValueError(f"AI 服务返回 HTTP {exc.code} {detail}") from None
    except urllib.error.URLError as exc:
        raise ValueError(f"无法连接 AI 服务：{exc.reason}") from None
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("AI 响应格式异常（缺少 choices）") from None
    parsed = _extract_json(content)
    if not isinstance(parsed, dict):
        raise ValueError("AI 响应不是对象")
    return parsed
