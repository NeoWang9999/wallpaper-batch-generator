# -*- coding: utf-8 -*-
"""定制能量壁纸生成脚本。

读 同目录 定制订单.yaml -> 渲染 custom/定制-复合符文.md prompt -> 调 gpt-image-2 出图
-> 渲染 custom/设计说明.md.tpl 写客户专属说明文档 -> 全部落到
   001-wallpapers/产品物料/CustomOrders/<客户姓名>-<时间戳>/

复用 generate.py 的凭证解析与 generate_image。
"""
from __future__ import annotations

import os
import random
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

# 复用 generate.py 的逻辑
from generate import (
    ensure_v1_base_url,
    generate_image,
    load_yaml_config,
    resolve_credentials,
)
from bazi import BaziFacts, compute_bazi, parse_solar_input


# 卢恩字母 -> 中文释义（用于设计说明文档）
RUNE_MEANINGS: dict[str, str] = {
    "Fehu":     "财富、流动资源、丰饶",
    "Jera":     "收获、循环回报、好年景",
    "Gebo":     "馈赠、缘分、平等的爱",
    "Wunjo":    "喜悦、和谐、幸福感",
    "Eihwaz":   "转化、坚韧、突破停滞",
    "Sowilo":   "太阳、活力、目标达成",
    "Tiwaz":    "正义、勇气、贵人扶持",
    "Mannaz":   "人际、智慧、合作",
    "Ansuz":    "智慧、洞察、清晰表达",
    "Uruz":     "生命力、原始力量、健康",
    "Algiz":    "守护、屏障、神性庇佑",
    "Othala":   "家宅、传承、归属",
    "Thurisaz": "防御反制、化解阻碍",
}


# 功效 -> 卢恩字母组（与 templates/符文-万花筒.md 保持一致）
EFFECT_RUNES: dict[str, list[tuple[str, str]]] = {
    "财富":     [("Fehu", "ᚠ"), ("Jera", "ᛃ")],
    "爱情桃花": [("Gebo", "ᚷ"), ("Wunjo", "ᚹ")],
    "减脂瘦身": [("Eihwaz", "ᛇ"), ("Sowilo", "ᛋ")],
    "事业贵人": [("Tiwaz", "ᛏ"), ("Mannaz", "ᛗ")],
    "考试上岸": [("Ansuz", "ᚨ"), ("Tiwaz", "ᛏ")],
    "身体健康": [("Uruz", "ᚢ"), ("Algiz", "ᛉ")],
    "家人平安": [("Othala", "ᛟ"), ("Algiz", "ᛉ")],
    "化解小人": [("Thurisaz", "ᚦ"), ("Algiz", "ᛉ")],
}


# 功效 -> 一句气息描述（用于设计说明文档）
EFFECT_VIBE: dict[str, str] = {
    "财富":     "流向丰盛与稳定财气",
    "爱情桃花": "温柔吸引良缘与桃花",
    "减脂瘦身": "转化体态、活力轻盈",
    "事业贵人": "贵人扶持、事业稳进",
    "考试上岸": "思路清明、笔下有神",
    "身体健康": "生命力守护、长久康健",
    "家人平安": "家宅安宁、亲人康泰",
    "化解小人": "反弹冲撞、屏障守护",
}


# 功效 -> 配色池（直接沿用 templates/符文-万花筒.md 的 main_palette）
EFFECT_PALETTES: dict[str, list[str]] = {
    "财富": [
        "金色 + 翡翠绿 + 奶油白",
        "琥珀黄 + 孔雀蓝 + 象牙白",
        "暖金色 + 橄榄绿 + 香槟白",
        "柠檬黄 + 深紫色 + 米白",
        "赤陶橙 + 苔藓绿 + 金色",
        "蜂蜜黄 + 青绿色 + 奶油白",
        "古铜金 + 松石绿 + 暖白",
        "明黄色 + 葡萄紫 + 白色",
    ],
    "爱情桃花": [
        "桃粉色 + 橄榄绿 + 奶油白",
        "玫瑰粉 + 酒红色 + 香槟金",
        "珊瑚粉 + 青绿色 + 白色",
        "樱花粉 + 暖橙色 + 米白",
        "红色 + 淡粉色 + 奶油白",
        "粉紫色 + 杏色 + 白色",
        "桃色 + 绿色 + 金色",
        "莓果红 + 淡紫色 + 暖白",
    ],
    "减脂瘦身": [
        "青绿色 + 柠檬黄 + 白色",
        "薄荷绿 + 深绿色 + 米白",
        "草绿色 + 橙色 + 奶油白",
        "湖蓝色 + 青绿色 + 暖白",
        "青柠绿 + 紫色 + 白色",
        "橄榄绿 + 杏色 + 白色",
        "绿色 + 蓝紫色 + 银白色",
        "浅绿色 + 暖黄色 + 白色",
    ],
    "事业贵人": [
        "朱砂红 + 金色 + 米白",
        "深紫色 + 香槟金 + 白色",
        "靛蓝色 + 橙色 + 暖白",
        "墨绿色 + 金色 + 奶油白",
        "酒红色 + 紫色 + 香槟色",
        "钴蓝色 + 朱砂红 + 白色",
        "深灰色 + 金色 + 白色",
        "赤陶色 + 孔雀蓝 + 米白",
    ],
    "考试上岸": [
        "靛蓝色 + 金色 + 白色",
        "深蓝色 + 橙色 + 米白",
        "紫色 + 黄色 + 白色",
        "宝蓝色 + 银白色 + 淡黄色",
        "蓝绿色 + 金色 + 暖白",
        "墨蓝色 + 青色 + 白色",
        "藏蓝色 + 红色 + 米白",
        "蓝紫色 + 香槟金 + 白色",
    ],
    "身体健康": [
        "绿色 + 奶油白 + 金色",
        "橄榄绿 + 杏色 + 白色",
        "青绿色 + 暖黄色 + 米白",
        "翠绿色 + 深蓝色 + 白色",
        "草绿色 + 珊瑚橙 + 奶油白",
        "松石绿 + 银白色 + 淡黄色",
        "艾草绿 + 香槟色 + 白色",
        "深绿色 + 金色 + 暖白",
    ],
    "家人平安": [
        "奶油白 + 金色 + 淡黄色",
        "暖橙色 + 米白 + 橄榄绿",
        "杏色 + 绿色 + 白色",
        "香槟色 + 浅棕色 + 暖白",
        "朱砂红 + 金色 + 米白",
        "淡黄色 + 天青色 + 白色",
        "暖白 + 粉杏色 + 金色",
        "米色 + 青绿色 + 香槟金",
    ],
    "化解小人": [
        "深紫色 + 银白色 + 黑色",
        "靛蓝色 + 金色 + 白色",
        "墨绿色 + 朱砂红 + 米白",
        "深蓝色 + 青绿色 + 银色",
        "黑色 + 紫色 + 金色",
        "深灰色 + 蓝紫色 + 白色",
        "暗红色 + 深紫色 + 银白色",
        "孔雀蓝 + 橙色 + 黑色",
    ],
}


SCRIPT_DIR = Path(__file__).parent
ORDER_YAML = SCRIPT_DIR / "定制订单.yaml"
PROMPT_TEMPLATE = SCRIPT_DIR / "custom" / "定制-复合符文.md"
DOC_TEMPLATE = SCRIPT_DIR / "custom" / "设计说明.md.tpl"
DOC_AI_SYSTEM = SCRIPT_DIR / "custom" / "设计说明_system.md"
DOC_AI_USER_TPL = SCRIPT_DIR / "custom" / "设计说明_user.md.tpl"

# 固定追加在 AI 输出末尾的「使用建议」+ 收尾。AI 不再生成这部分。
FIXED_FOOTER = """

## 三、使用建议

- 设为手机壁纸长期陪伴 —— 每日打开手机即与符文能量共振，无需刻意凝视，余光所及就够
- 这张壁纸基于你专属的命理结构设计，请尽量自留 —— 一旦转发给他人，私属能量会被稀释
- 不必为了"激活"而做任何仪式动作，意念越自然，符号越能稳定运作

---

Made with care · Luma Studio
"""

# 输出根目录：001-wallpapers/产品物料/CustomOrders/
WALLPAPERS_DIR = SCRIPT_DIR.parent.parent
OUTPUT_ROOT = WALLPAPERS_DIR / "产品物料" / "CustomOrders"

# 文件名/路径里禁止出现的字符
_INVALID_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_for_path(name: str) -> str:
    """把客户姓名等转成可作目录名的安全字符串。"""
    cleaned = _INVALID_PATH_CHARS.sub("_", name).strip().strip(".")
    return cleaned or "客户"


def load_order(yaml_path: Path) -> dict:
    if not yaml_path.exists():
        raise SystemExit(f"[错误] 找不到订单文件：{yaml_path}\n请先在该文件里填客户信息。")
    with yaml_path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise SystemExit(f"[错误] 订单 YAML 顶层必须是 mapping：{yaml_path}")
    return data


def validate_order(order: dict) -> tuple[dict, list[str]]:
    """返回 (customer, effects)。任何异常直接退出。

    customer.出生 可以是：
      - dict: {公历: ..., 阴历: ...} （至少一个非空）
      - str:  旧格式兼容，直接当阴历存档
      - None: 不填也可以（反正不会写入给客户的文档）
    本函数只帮你检查顺手提醒，不报错。
    """
    customer = order.get("客户") or {}
    if not isinstance(customer, dict):
        raise SystemExit("[错误] 订单 YAML 缺少 `客户` 字段或格式不对。")
    name = str(customer.get("姓名") or "").strip()
    if not name:
        raise SystemExit("[错误] `客户.姓名` 不能为空（仅用于命名输出目录）。")

    effects = order.get("功效") or []
    if not isinstance(effects, list):
        raise SystemExit("[错误] `功效` 必须是列表。")
    effects = [str(e).strip() for e in effects if str(e).strip()]
    if not 1 <= len(effects) <= 3:
        raise SystemExit(f"[错误] `功效` 必须是 1-3 项，当前 {len(effects)} 项。")
    invalid = [e for e in effects if e not in EFFECT_RUNES]
    if invalid:
        legal = " / ".join(EFFECT_RUNES.keys())
        raise SystemExit(f"[错误] 功效不在合法集合内：{invalid}\n合法值：{legal}")
    # 去重保序
    seen, unique = set(), []
    for e in effects:
        if e not in seen:
            seen.add(e)
            unique.append(e)
    return customer, unique


def collect_runes(effects: list[str]) -> list[tuple[str, str]]:
    """按功效收集卢恩字母，去重保序。返回 [(name, glyph), ...]"""
    seen, runes = set(), []
    for eff in effects:
        for name, glyph in EFFECT_RUNES[eff]:
            if name not in seen:
                seen.add(name)
                runes.append((name, glyph))
    return runes


def _strip_trailing_sections(md_text: str) -> str:
    """剥掉 AI 误生成的「使用建议」节与结尾署名，让 FIXED_FOOTER 干净接上。

    具体：扫到第一个 `## 三、`、或单独的 `---` 分隔线之后，全部砍掉。
    """
    lines = md_text.splitlines()
    cut_at: int | None = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("## 三") or stripped.startswith("## 三、"):
            cut_at = i
            break
        if stripped == "---":
            # 文档体里不应有横线分隔；遇到就当作结尾分隔
            cut_at = i
            break
        if "Made with care" in stripped:
            cut_at = i
            break
    if cut_at is not None:
        lines = lines[:cut_at]
    # 去掉末尾空行，便于和 FIXED_FOOTER 拼接
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def render(template_text: str, vars_map: dict[str, str]) -> str:
    out = template_text
    for k, v in vars_map.items():
        out = out.replace(f"{{{{{k}}}}}", v)
    return out


_PDF_CSS = """
@page { size: A4; margin: 22mm 20mm; }
html, body {
  font-family: "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB",
               "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
  color: #2b2b2b;
  line-height: 1.85;
  font-size: 14px;
}
h1 {
  font-size: 26px;
  text-align: center;
  color: #1a1a1a;
  margin: 0 0 6px 0;
  letter-spacing: 1px;
}
h1 + blockquote {
  text-align: center;
  color: #8a7a4a;
  border: none;
  background: transparent;
  padding: 0;
  margin: 0 0 18px 0;
  font-style: italic;
  font-size: 13px;
}
h2 {
  font-size: 17px;
  color: #1a1a1a;
  margin: 28px 0 10px 0;
  padding-bottom: 6px;
  border-bottom: 1px solid #d4af37;
}
p { margin: 8px 0; }
ul { margin: 8px 0; padding-left: 22px; }
li { margin: 6px 0; }
strong { color: #6b4f1d; }
hr {
  border: none;
  border-top: 1px dashed #c8c0a8;
  margin: 22px 0;
}
blockquote {
  border-left: 3px solid #d4af37;
  background: #faf7ee;
  padding: 6px 14px;
  color: #555;
  margin: 12px 0;
}
"""


def chat_complete(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    reasoning_effort: str | None = None,
) -> str:
    """调 chat 模型，返回纯文本。失败抛异常。

    base_url 直传，调用方负责带上 /v1 / /v3 等后缀。
    如果 reasoning_effort 非空（gpt-5 / o1 / o3 系列推理模型），会以 extra_body 传入；
    推理模型不支持自定义 temperature，所以不传。
    """
    from openai import OpenAI
    client = OpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=180.0,
        max_retries=2,
    )
    kwargs: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if reasoning_effort:
        # 推理模型走 reasoning_effort，不设 temperature
        kwargs["extra_body"] = {"reasoning_effort": reasoning_effort}
    else:
        kwargs["temperature"] = 0.85
    resp = client.chat.completions.create(**kwargs)
    if not resp.choices:
        raise RuntimeError("chat completion 返回空 choices")
    text = resp.choices[0].message.content or ""
    text = text.strip()
    # 偶尔模型会用 ```markdown ... ``` 包裹整个文档，剥掉
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def chat_with_fallback(
    *,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, str]:
    """先试 OpenAI，失败则回退到 ARK。返回 (text, source_label)。

    source_label 为 "openai:<model>" 或 "ark:<model>" 。
    两者都不可用 -> 抛异常。
    """
    # 主用：OpenAI 兼容接口
    primary_url = os.environ.get("OPENAI_BASE_URL")
    primary_key = os.environ.get("OPENAI_API_KEY")
    primary_model = os.environ.get("OPENAI_MODEL") or "gpt-4o-mini"
    primary_reff = (os.environ.get("OPENAI_REASONING_EFFORT") or "").strip() or None
    primary_err: Exception | None = None
    if primary_url and primary_key:
        try:
            text = chat_complete(
                base_url=ensure_v1_base_url(primary_url),
                api_key=primary_key,
                model=primary_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                reasoning_effort=primary_reff,
            )
            if text:
                return text, f"openai:{primary_model}"
            primary_err = RuntimeError("返回空文本")
        except Exception as exc:
            primary_err = exc
            print(f"      [AI] 主用 OpenAI 失败：{type(exc).__name__}: {exc}")
    else:
        primary_err = RuntimeError("OPENAI_BASE_URL / OPENAI_API_KEY 未配置")
        print(f"      [AI] 主用跳过：{primary_err}")

    # 兜底：ARK（火山方舟）
    ark_url = os.environ.get("ARK_BASE_URL")
    ark_key = os.environ.get("ARK_API_KEY")
    ark_model = os.environ.get("ARK_MODEL")
    if not ark_model:
        ark_models = os.environ.get("ARK_MODELS") or ""
        ark_model = ark_models.split(",")[0].strip() if ark_models else ""
    if ark_url and ark_key and ark_model:
        print(f"      [AI] 兜底切到 ARK：{ark_model}")
        text = chat_complete(
            base_url=ark_url.rstrip("/"),
            api_key=ark_key,
            model=ark_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            reasoning_effort=None,  # ARK 不传推理参数
        )
        if text:
            return text, f"ark:{ark_model}"
        raise RuntimeError("ARK 返回空文本")

    # 两个都没 -> 抛出 primary 异常
    if primary_err:
        raise primary_err
    raise RuntimeError("无可用文本模型凭证")


def build_design_doc(
    *,
    customer_name: str,
    customer_notes: str,
    bazi_facts: BaziFacts | None,
    effects: list[str],
    runes: list[tuple[str, str]],
    main_palette: str,
) -> tuple[str, str]:
    """生成设计说明文档。返回 (markdown_text, source) 。

    source 为 "ai" / "template"。
    bazi_facts 为 None -> 走模板（无命理章节）
    bazi_facts 有值   -> 调 AI；失败也如下回退模板
    """
    rune_details_block = "\n".join(
        f"- **{n} {g}** —— {RUNE_MEANINGS.get(n, '专属能量')}"
        for n, g in runes
    )
    effects_list_pretty = " / ".join(effects)
    primary_effect = effects[0]

    if bazi_facts is not None:
        # AI 路线
        effects_list_block = "\n".join(
            f"- {i+1}. {eff}" for i, eff in enumerate(effects)
        )
        rune_list_block = "\n".join(
            f"- {n} {g}——{RUNE_MEANINGS.get(n, '专属能量')}"
            for n, g in runes
        )
        user_prompt = render(
            DOC_AI_USER_TPL.read_text(encoding="utf-8"),
            {
                **bazi_facts.to_dict(),
                "customer_name": customer_name,
                "customer_notes": customer_notes or "(未提供备注)",
                "effects_list_block": effects_list_block,
                "rune_list_block": rune_list_block,
                "main_palette": main_palette,
            },
        )
        system_prompt = DOC_AI_SYSTEM.read_text(encoding="utf-8")
        try:
            text, source = chat_with_fallback(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
            text = _strip_trailing_sections(text) + FIXED_FOOTER
            return text, source
        except Exception as exc:
            print(f"      [AI] {type(exc).__name__}: {exc}")
            print("      [AI] 主用 + 兜底都失败，回退到模板版（不包含命理讲述）")

    # 模板路线（无 bazi 或 AI 失败）
    vibe_line = " × ".join(EFFECT_VIBE.get(e, e) for e in effects)
    text = render(DOC_TEMPLATE.read_text(encoding="utf-8"), {
        "effects_list_pretty": effects_list_pretty,
        "primary_effect": primary_effect,
        "rune_details_block": rune_details_block,
        "main_palette": main_palette,
        "vibe_line": vibe_line,
    })
    return text, "template"


def render_pdf(md_text: str, pdf_path: Path) -> bool:
    """MD -> HTML -> PDF（Playwright + Chromium）。失败返回 False，不抛异常。"""
    try:
        import markdown  # type: ignore
    except ImportError:
        print("      [跳过 PDF] 未装 `markdown` 库，运行：pip install markdown")
        return False
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        print("      [跳过 PDF] 未装 `playwright`，运行：pip install playwright")
        return False

    body_html = markdown.markdown(md_text, extensions=["extra"])
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{_PDF_CSS}</style></head><body>{body_html}</body></html>"
    )
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content(html, wait_until="load")
                page.pdf(
                    path=str(pdf_path),
                    format="A4",
                    margin={"top": "22mm", "bottom": "22mm",
                            "left": "20mm", "right": "20mm"},
                    print_background=True,
                )
            finally:
                browser.close()
        return True
    except Exception as exc:
        print(f"      [跳过 PDF] {type(exc).__name__}: {exc}")
        msg = str(exc).lower()
        if "executable" in msg or "chromium" in msg or "browsertype.launch" in msg:
            print("      [提示] Chromium 未安装，运行：playwright install chromium")
        return False


def main() -> int:
    order = load_order(ORDER_YAML)
    customer, effects = validate_order(order)

    name = str(customer["姓名"]).strip()

    # 解析出生公历 -> 计算八字事实（可选；缺则走模板路线）
    birth_field = customer.get("出生")
    solar_value = None
    if isinstance(birth_field, dict):
        solar_value = birth_field.get("公历")
    bazi_facts: BaziFacts | None = None
    solar_dt = parse_solar_input(solar_value) if solar_value is not None else None
    if solar_dt is not None:
        bazi_facts = compute_bazi(solar_dt)

    # 收集卢恩 + 配色（用首个功效作为主功效定调色）
    runes = collect_runes(effects)
    bindrune_runes_pretty = " + ".join(f"{n} {g}" for n, g in runes)
    primary_effect = effects[0]
    main_palette = random.choice(EFFECT_PALETTES[primary_effect])
    effects_list_pretty = " / ".join(effects)

    # 渲染出图 prompt
    prompt_template = PROMPT_TEMPLATE.read_text(encoding="utf-8")
    prompt = render(prompt_template, {
        "bindrune_runes_pretty": bindrune_runes_pretty,
        "main_palette": main_palette,
    })

    # 准备输出目录
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    order_dir = OUTPUT_ROOT / f"{sanitize_for_path(name)}-{ts}"
    order_dir.mkdir(parents=True, exist_ok=True)
    img_path = order_dir / "wallpaper.png"
    doc_path = order_dir / "设计说明.md"
    pdf_path = order_dir / "设计说明.pdf"
    prompt_path = order_dir / "prompt.md"

    # 读 config.yaml 取 size/quality。
    # 文本模型从 .env 读：
    #   主用 OPENAI_MODEL (+ OPENAI_REASONING_EFFORT)
    #   兜底 ARK_MODEL 或 ARK_MODELS 首项
    cfg = load_yaml_config(SCRIPT_DIR / "config.yaml")
    image_cfg = cfg.get("image") or {}
    size = image_cfg.get("size") or "1440x3200"
    quality = image_cfg.get("quality") or "medium"
    text_model = os.environ.get("OPENAI_MODEL") or "gpt-4o-mini"
    reasoning_effort = (os.environ.get("OPENAI_REASONING_EFFORT") or "").strip() or None
    ark_model_pretty = os.environ.get("ARK_MODEL") or (
        (os.environ.get("ARK_MODELS") or "").split(",")[0].strip()
    ) or "(未配置)"

    # 解析 API 凭证
    base_url, api_key, source = resolve_credentials(None, None)

    print("====================================")
    print("  定制能量壁纸 · 单单生成")
    print("====================================")
    print(f"客户（存档） : {name}")
    if bazi_facts:
        print(f"八字四柱     : {bazi_facts.bazi_pretty}")
        print(f"五行分布     : {bazi_facts.wuxing_pretty}  ({bazi_facts.wuxing_feature})")
        print(f"星座/生肖    : {bazi_facts.star_zodiac} / {bazi_facts.chinese_zodiac}")
    else:
        print("八字事实     : (未提供公历，跳过命理计算，设计说明走模板版)")
    print(f"所选功效     : {effects_list_pretty}")
    print(f"复合符文     : {bindrune_runes_pretty}")
    print(f"主色调       : {main_palette}")
    print(f"输出目录     : {order_dir}")
    print(f"Config 来源  : {source}")
    print(f"Base URL     : {ensure_v1_base_url(base_url)}")
    print(f"图片尺寸     : {size}    质量: {quality}")
    if reasoning_effort:
        print(f"文本主用     : {text_model}    reasoning_effort: {reasoning_effort}")
    else:
        print(f"文本主用     : {text_model}")
    print(f"文本兜底     : ARK / {ark_model_pretty}")
    print("------------------------------------")

    # 出图
    print("[1/4] 调用 gpt-image-2 生成壁纸 ...")
    generate_image(
        base_url=base_url,
        api_key=api_key,
        prompt=prompt,
        size=size,
        quality=quality,
        output_path=img_path,
    )
    print(f"      -> {img_path}")

    # 生成 + 写设计说明（AI 优先，失败回退模板）
    customer_notes = str(order.get("备注") or "").strip()
    print("[2/4] 生成设计说明文档 (MD) ...")
    if customer_notes:
        print(f"      客户备注：{customer_notes}")
    design_doc, doc_source = build_design_doc(
        customer_name=name,
        customer_notes=customer_notes,
        bazi_facts=bazi_facts,
        effects=effects,
        runes=runes,
        main_palette=main_palette,
    )
    doc_path.write_text(design_doc, encoding="utf-8")
    print(f"      -> {doc_path}  (source: {doc_source})")

    # 渲染 PDF（失败不报错，仅提示）
    print("[3/4] 渲染设计说明 (PDF) ...")
    if render_pdf(design_doc, pdf_path):
        print(f"      -> {pdf_path}")
    else:
        print("      -> 跳过（MD 已保留）")

    # 存档 prompt
    print("[4/4] 存档 prompt ...")
    archive = (
        f"# 定制订单 prompt 存档\n\n"
        f"- **客户**: {name}\n"
        f"- **功效**: {effects_list_pretty}\n"
        f"- **复合符文**: {bindrune_runes_pretty}\n"
        f"- **主色调**: {main_palette}\n"
        f"- **尺寸**: {size}\n"
        f"- **质量**: {quality}\n"
        f"- **生成时间**: {ts}\n\n"
        f"## Prompt\n\n{prompt}\n"
    )
    prompt_path.write_text(archive, encoding="utf-8")
    print(f"      -> {prompt_path}")

    print("------------------------------------")
    print("[完成] 全部产物已就绪。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
