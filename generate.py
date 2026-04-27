from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import json
import os
import random
import re
import sys
import time
from pathlib import Path

import httpx
import yaml
from openai import OpenAI


def _load_dotenv(env_path: Path) -> None:
    """极简 .env 加载器：将 KEY=VALUE 填入 os.environ（不覆盖已存在的）。"""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(Path(__file__).parent / ".env")


CODEX_DIR = Path.home() / ".codex"
CONFIG_PATH = CODEX_DIR / "config.toml"
AUTH_PATH = CODEX_DIR / "auth.json"


def first_non_empty(*values: str | None) -> str | None:
    for value in values:
        if value and value.strip():
            return value.strip()
    return None


def read_toml_key(config_text: str, key: str) -> str:
    prefix = f'{key} = "'
    for line in config_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix) and stripped.endswith('"'):
            return stripped[len(prefix) : -1]
    raise KeyError(f"Missing TOML key: {key}")


def read_toml_table_key(config_text: str, table: str, key: str) -> str:
    current_table = None
    table_header = f"[{table}]"
    prefix = f'{key} = "'
    for line in config_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            current_table = stripped
            continue
        if current_table == table_header and stripped.startswith(prefix) and stripped.endswith('"'):
            return stripped[len(prefix) : -1]
    raise KeyError(f"Missing TOML key: [{table}] {key}")


def load_codex_config() -> tuple[str | None, str | None]:
    if not CONFIG_PATH.exists() or not AUTH_PATH.exists():
        return None, None

    config_text = CONFIG_PATH.read_text(encoding="utf-8")
    with AUTH_PATH.open("r", encoding="utf-8") as file:
        auth = json.load(file)

    provider_name = read_toml_key(config_text, "model_provider")
    base_url = read_toml_table_key(
        config_text,
        f"model_providers.{provider_name}",
        "base_url",
    )
    api_key = auth.get("OPENAI_API_KEY")
    return base_url, api_key


def resolve_credentials(
    cli_base_url: str | None,
    cli_api_key: str | None,
) -> tuple[str, str, str]:
    env_base_url = first_non_empty(
        os.getenv("OPENAI_BASE_URL"),
        os.getenv("OPENAI_API_BASE"),
        os.getenv("KUAIPAO_BASE_URL"),
        os.getenv("CC_SWITCH_OPENAI_BASE_URL"),
    )
    env_api_key = first_non_empty(
        os.getenv("OPENAI_API_KEY"),
        os.getenv("KUAIPAO_API_KEY"),
        os.getenv("CC_SWITCH_OPENAI_API_KEY"),
    )

    codex_base_url, codex_api_key = load_codex_config()

    base_url = first_non_empty(cli_base_url, env_base_url, codex_base_url)
    api_key = first_non_empty(cli_api_key, env_api_key, codex_api_key)

    if cli_base_url or cli_api_key:
        source = "CLI arguments"
    elif env_base_url or env_api_key:
        source = "environment variables"
    elif codex_base_url or codex_api_key:
        source = ".codex config"
    else:
        source = "unknown"

    if not base_url or not api_key:
        raise RuntimeError(
            "Missing API configuration. Provide --base-url/--api-key, "
            "or set OPENAI_BASE_URL and OPENAI_API_KEY in CC Switch."
        )

    return base_url.rstrip("/"), api_key, source


def ensure_v1_base_url(base_url: str) -> str:
    return base_url if base_url.endswith("/v1") else f"{base_url}/v1"


def load_yaml_config(path: Path) -> dict:
    """读 YAML 配置文件。文件不存在返回空字典。"""
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as exc:
        raise RuntimeError(f"Failed to parse config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Config {path} must be a YAML mapping at top level")
    return data


def parse_frontmatter(content: str) -> tuple[dict, str]:
    """解析 YAML frontmatter，返回 (frontmatter_data, body)。无 frontmatter 时返回 ({}, content)。"""
    if not content.startswith("---"):
        return {}, content
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content
    try:
        fm_data = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError:
        return {}, content
    return fm_data, parts[2].strip()


def find_template(templates_dir: Path, query: str) -> Path:
    """查找模板：支持相对路径、忽略 .md 后缀、文件名模糊匹配。"""
    query = query.replace("\\", "/").strip()
    direct = templates_dir / query
    if not direct.suffix:
        direct = direct.with_suffix(".md")
    if direct.exists():
        return direct
    target = Path(query).stem
    for md_file in templates_dir.rglob("*.md"):
        if md_file.stem == target or target and target in md_file.stem:
            return md_file
    raise FileNotFoundError(f"找不到模板: {query}")


def _extract_theme_names(template_path: Path) -> list[str]:
    """读模板的 theme group，返回所有 theme_name；无 theme group 返回 []。"""
    content = template_path.read_text(encoding="utf-8")
    fm_data, _ = parse_frontmatter(content)
    var_pool = (fm_data or {}).get("variables", {}) or {}
    theme_group = var_pool.get("theme")
    if not isinstance(theme_group, list):
        return []
    names = []
    for item in theme_group:
        if isinstance(item, dict) and "theme_name" in item:
            names.append(str(item["theme_name"]))
    return names


def render_template(template_path: Path, pinned_theme_name: str | None = None) -> tuple[str, dict]:
    """解析 frontmatter 的 variables，为正文中的 {{var}} 随机选一个值。返回 (prompt, chosen_vars)。

    变量两种类型：
      - 普通变量：`key: [v1, v2, ...]`，独立随机选一个
      - 分组变量（group，保证字段配对）：`key: [{sub1: v, sub2: v}, {sub1: v, sub2: v}]`
        随机选一个 dict，将其所有字段注入变量池；正文中直接引用 sub1/sub2

    `pinned_theme_name` 不为 None 时：在 `theme` group 内按 theme_name 匹配固定选中
    （匹配不到则回退到随机），用于 interactive 模式让用户指定主题。
    """
    content = template_path.read_text(encoding="utf-8")
    fm_data, body = parse_frontmatter(content)
    required_vars = list(set(re.findall(r"\{\{(\w+)\}\}", body)))
    if not required_vars:
        return body, {}
    var_pool = (fm_data or {}).get("variables", {}) or {}

    # 展开 group 变量：list of dict -> 随机选一个 dict，字段注入 flat_pool
    flat_pool: dict = {}
    for key, val in var_pool.items():
        if isinstance(val, list) and val and all(isinstance(item, dict) for item in val):
            group_choice = None
            # 仅 `theme` group 支持外部 pin（按 theme_name 匹配）
            if key == "theme" and pinned_theme_name is not None:
                for item in val:
                    if str(item.get("theme_name", "")) == pinned_theme_name:
                        group_choice = item
                        break
            if group_choice is None:
                group_choice = random.choice(val)
            for sub_key, sub_val in group_choice.items():
                flat_pool[sub_key] = sub_val
        else:
            flat_pool[key] = val

    chosen: dict[str, str] = {}
    missing: list[str] = []
    for var in required_vars:
        values = flat_pool.get(var)
        if isinstance(values, list) and values:
            chosen[var] = str(random.choice(values))
        elif values not in (None, [], ""):
            chosen[var] = str(values)
        else:
            missing.append(var)
            chosen[var] = f"[{var}]"
    result = body
    for var, value in chosen.items():
        result = result.replace(f"{{{{{var}}}}}", value)
    if missing:
        print(f"[警告] 模板 {template_path.name} 缺少变量定义: {missing}", file=sys.stderr)
    return result, chosen


def list_templates(templates_dir: Path) -> None:
    """列出所有可用模板。"""
    print(f"\n模板目录: {templates_dir}")
    md_files = sorted(templates_dir.rglob("*.md"))
    if not md_files:
        print("  (无模板)")
        return
    for md in md_files:
        rel = md.relative_to(templates_dir).with_suffix("")
        print(f"  - {rel.as_posix()}")


def _ask_theme_for(template_path: Path, templates_dir: Path) -> str | None:
    """对一个模板询问主题选择。返回 pinned theme_name，或 None 表示随机。
    模板若 theme 数 <=1 则直接返回 None（无需询问）。"""
    themes = _extract_theme_names(template_path)
    if len(themes) <= 1:
        return None
    rel = template_path.relative_to(templates_dir).with_suffix("")
    print(f"\n模板「{rel.as_posix()}」可选主题：")
    for i, t in enumerate(themes, 1):
        print(f"  [{i}] {t}")
    print("  [A] 随机")
    sel = input("选主题编号（默认 A 随机）: ").strip().lower() or "a"
    if sel == "a":
        return None
    try:
        idx = int(sel) - 1
        if not 0 <= idx < len(themes):
            raise ValueError
        return themes[idx]
    except ValueError:
        print(f"[警告] 无效选择: {sel}，回退到随机", file=sys.stderr)
        return None


def interactive_mode(templates_dir: Path) -> list[tuple[Path, int, str | None]]:
    """交互选择模板、主题、张数。返回 [(template_path, count, pinned_theme_name), ...]。
    用户取消返回空列表。pinned_theme_name 为 None 表示该模板随机选主题。"""
    md_files = sorted(templates_dir.rglob("*.md"))
    if not md_files:
        print("[错误] templates/ 下没有模板文件", file=sys.stderr)
        return []
    print()
    print("可用模板：")
    for i, md in enumerate(md_files, 1):
        rel = md.relative_to(templates_dir).with_suffix("")
        print(f"  [{i}] {rel.as_posix()}")
    print("  [A] 全部模板每个都生成")
    print()

    sel = input("请选择模板编号（单选如 1；或 A 全选）: ").strip().lower()
    if not sel:
        print("已取消")
        return []

    if sel == "a":
        selected = list(md_files)
    else:
        try:
            idx = int(sel) - 1
            if not 0 <= idx < len(md_files):
                raise ValueError
        except ValueError:
            print(f"[错误] 无效选择: {sel}", file=sys.stderr)
            return []
        selected = [md_files[idx]]

    # 对每个选中的模板询问主题（仅当主题数 > 1 时才问）
    template_themes: list[tuple[Path, str | None]] = [
        (tmpl, _ask_theme_for(tmpl, templates_dir)) for tmpl in selected
    ]

    count_str = input("\n每个模板生成几张？（默认 1）: ").strip() or "1"
    try:
        count = max(1, int(count_str))
    except ValueError:
        count = 1

    return [(tmpl, count, theme) for tmpl, theme in template_themes]


def _save_prompt_md(out_path: Path, rel: Path, chosen: dict, prompt: str, size: str, quality: str) -> None:
    """图片保存后，写同名 -prompt.md 存档（方便回溯每张图的模板/变量/prompt）。"""
    prompt_md_path = out_path.with_name(out_path.stem + "-prompt.md")
    chosen_lines = "\n".join(f"- **{k}**: {v}" for k, v in chosen.items())
    prompt_md_path.write_text(
        f"# {out_path.stem}\n\n"
        f"- **模板**: {rel.as_posix()}\n"
        f"- **尺寸**: {size}\n"
        f"- **质量**: {quality}\n\n"
        f"## 随机选中的变量\n"
        f"{chosen_lines}\n\n"
        f"## Prompt\n\n"
        f"{prompt}\n",
        encoding="utf-8",
    )


def generate_batch(
    tasks: list[tuple[Path, int, str | None]],
    templates_dir: Path,
    outputs_root: Path,
    base_url: str,
    api_key: str,
    size: str,
    quality: str,
    concurrency: int = 3,
) -> int:
    """并发批量生成；失败任务自动串行重试一次。返回成功张数。
    每个 task 第三项 pinned_theme_name 用于固定 theme group 选择，None 表示随机。"""
    # Prepare: 串行 render 所有任务（CPU 轻量，锁定每张图用的变量组合）
    jobs = []
    for tmpl_path, count, pinned_theme in tasks:
        rel = tmpl_path.relative_to(templates_dir).with_suffix("")
        flat_prefix = rel.as_posix().replace("/", "_")
        for i in range(count):
            prompt, chosen = render_template(tmpl_path, pinned_theme_name=pinned_theme)
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            out_name = f"{flat_prefix}_{i+1:02d}_{ts}.png"
            out_path = (outputs_root / out_name).resolve()
            jobs.append({
                "idx": len(jobs) + 1,
                "rel": rel,
                "prompt": prompt,
                "chosen": chosen,
                "out_path": out_path,
            })

    total = len(jobs)
    outputs_root.mkdir(parents=True, exist_ok=True)

    def run_one(job: dict) -> tuple[bool, Exception | None]:
        """单个任务：调 API + 保 png + 保 prompt.md。返回 (ok, exc)。"""
        lines = [f"\n[{job['idx']}/{total}] {job['rel'].as_posix()}"]
        lines.extend(f"  {k} = {v}" for k, v in job["chosen"].items())
        lines.append(f"  Output: {job['out_path']}")
        try:
            generate_image(
                base_url=base_url,
                api_key=api_key,
                prompt=job["prompt"],
                size=size,
                quality=quality,
                output_path=job["out_path"],
            )
            _save_prompt_md(job["out_path"], job["rel"], job["chosen"], job["prompt"], size, quality)
            lines.append("  Saved (image + prompt).")
            print("\n".join(lines))
            return True, None
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            cause = exc.__cause__
            if cause is not None:
                detail += f" (caused by {type(cause).__name__}: {cause})"
            lines.append(f"  [FAIL] {detail}")
            print("\n".join(lines))
            return False, exc

    # 并发阶段
    workers = max(1, min(concurrency, total))
    print(f"\n=== 并发执行 ({workers} workers, {total} tasks) ===")
    failed_jobs: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(run_one, job): job for job in jobs}
        for fut in as_completed(futures):
            ok, _ = fut.result()
            if not ok:
                failed_jobs.append(futures[fut])

    # 失败任务串行重试，最多 3 次，每次之间线性退避（3s/6s/9s）
    # 中转站偶发抖动时立刻重试容易撞同一个坑，给服务端缓口气成功率高得多
    final_failures: list[dict] = []
    if failed_jobs:
        max_retries = 3
        print(f"\n=== 并发阶段 {len(failed_jobs)} 个失败，串行重试（最多 {max_retries} 次，带退避）===")
        for job in failed_jobs:
            ok = False
            for attempt in range(1, max_retries + 1):
                backoff = 3 * attempt
                print(f"\n  [retry {attempt}/{max_retries}] 等待 {backoff}s 后重试 [{job['idx']}] {job['rel'].as_posix()}")
                time.sleep(backoff)
                ok, _ = run_one(job)
                if ok:
                    break
            if not ok:
                final_failures.append(job)

    success = total - len(final_failures)
    if final_failures:
        print(f"\n[最终失败 {len(final_failures)}/{total}]")
        for job in final_failures:
            print(f"  - [{job['idx']}] {job['rel'].as_posix()}")
    return success


def save_image(image_base64: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(base64.b64decode(image_base64))


def download_image(image_url: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", image_url, follow_redirects=True, timeout=120.0) as response:
        response.raise_for_status()
        with output_path.open("wb") as file:
            for chunk in response.iter_bytes():
                file.write(chunk)


def resolve_output_path(output_value: str) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    raw_path = output_value.replace("{timestamp}", timestamp)
    output_path = Path(raw_path)

    if "{timestamp}" not in output_value and output_path.suffix:
        output_path = output_path.with_name(
            f"{output_path.stem}-{timestamp}{output_path.suffix}"
        )

    return output_path.resolve()


def generate_image(
    base_url: str,
    api_key: str,
    prompt: str,
    size: str,
    quality: str,
    output_path: Path,
) -> None:
    client = OpenAI(
        base_url=ensure_v1_base_url(base_url),
        api_key=api_key,
        timeout=300.0,
        max_retries=3,
    )
    result = client.images.generate(
        model="gpt-image-2",
        prompt=prompt,
        size=size,
        quality=quality,
    )
    image_data = result.data[0]

    if image_data.b64_json:
        save_image(image_data.b64_json, output_path)
        return

    if image_data.url:
        download_image(image_data.url, output_path)
        return

    raise RuntimeError("No image data returned from gpt-image-2.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Call gpt-image-2 through your CC Switch / Kuaipao OpenAI-compatible API."
    )
    parser.add_argument(
        "--prompt",
        default=(
            "A cinematic 9:16 poster of a futuristic neon city at night, "
            "rain reflections, volumetric lighting, ultra detailed, no text."
        ),
        help="Image prompt.",
    )
    parser.add_argument(
        "--prompt-file",
        help="Read the prompt from a UTF-8 text file instead of --prompt.",
    )
    parser.add_argument(
        "--size",
        default=None,
        help="图片尺寸（例 1024x1536 / 1440x3200）。优先级：CLI > config.yaml image.size > 默认 1024x1536。",
    )
    parser.add_argument(
        "--quality",
        default=None,
        help="图片质量。优先级：CLI > config.yaml image.quality > 默认 medium。可选 low / medium / high。",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="并发数。优先级：CLI > config.yaml image.concurrency > 默认 3。失败任务会自动串行重试一次。",
    )
    parser.add_argument(
        "--output",
        default="output/imagegen/kuaipao-gpt-image-2.png",
        help="（仅 --prompt/--prompt-file 模式）单张图的完整输出文件路径。",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="（--template/--interactive 模式）图片输出根目录。优先级：CLI > config.yaml output.dir > 默认 产品物料/CandidateMaterials。",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="YAML 配置文件路径。默认读脚本同目录 config.yaml；不存在时全用代码默认值。",
    )
    parser.add_argument(
        "--base-url",
        help="Override API base URL. If omitted, the script tries CC Switch env vars first.",
    )
    parser.add_argument(
        "--api-key",
        help="Override API key. If omitted, the script tries CC Switch env vars first.",
    )
    parser.add_argument(
        "--template", "-t",
        action="append",
        dest="templates",
        help="模板路径（如 符文-招财/聚财流金），可重复传入多个模板。",
    )
    parser.add_argument(
        "--count", "-n",
        type=int,
        default=1,
        help="每个 --template 生成几张（每次重新随机变量），默认 1。",
    )
    parser.add_argument(
        "--list-templates",
        action="store_true",
        help="列出所有可用模板后退出。",
    )
    parser.add_argument(
        "--interactive", "-i",
        action="store_true",
        help="交互式菜单选择模板与张数（供菜单 bat 调用）。",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    script_dir = Path(__file__).parent

    if args.list_templates:
        list_templates(script_dir / "templates")
        return 0

    templates_dir = script_dir / "templates"

    # 加载 YAML 配置（CLI 指定优先，否则同目录 config.yaml）
    config_path = Path(args.config).resolve() if args.config else (script_dir / "config.yaml")
    cfg = load_yaml_config(config_path)
    image_cfg = cfg.get("image") or {}
    output_cfg = cfg.get("output") or {}

    # 三层合并：CLI > config.yaml > 代码默认
    size = args.size or image_cfg.get("size") or "1024x1536"
    quality = args.quality or image_cfg.get("quality") or "medium"
    concurrency = args.concurrency or image_cfg.get("concurrency") or 3

    if args.output_dir:
        outputs_root = Path(args.output_dir).resolve()
    elif output_cfg.get("dir"):
        outputs_root = Path(output_cfg["dir"]).resolve()
    else:
        outputs_root = (script_dir.parent.parent / "产品物料" / "CandidateMaterials").resolve()

    try:
        base_url, api_key, source = resolve_credentials(args.base_url, args.api_key)
        print(f"Config source : {source}")
        print(f"Config file   : {config_path} {'(exists)' if config_path.exists() else '(missing, using defaults)'}")
        print(f"Base URL      : {ensure_v1_base_url(base_url)}")
        print(f"Output root   : {outputs_root}")
        print(f"Image size    : {size}   quality: {quality}   concurrency: {concurrency}")

        if args.interactive:
            tasks = interactive_mode(templates_dir)
            if not tasks:
                return 1
            done = generate_batch(tasks, templates_dir, outputs_root, base_url, api_key, size, quality, concurrency)
            print(f"\nAll done: {done} image(s) generated.")
            return 0

        if args.templates:
            tasks = [(find_template(templates_dir, q), args.count, None) for q in args.templates]
            done = generate_batch(tasks, templates_dir, outputs_root, base_url, api_key, size, quality, concurrency)
            print(f"\nAll done: {done} image(s) generated.")
            return 0

        prompt = args.prompt
        if args.prompt_file:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
            if not prompt:
                raise RuntimeError("Prompt file is empty.")

        output_path = resolve_output_path(args.output)
        print(f"Output: {output_path}")
        generate_image(
            base_url=base_url,
            api_key=api_key,
            prompt=prompt,
            size=size,
            quality=quality,
            output_path=output_path,
        )
    except Exception as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        return 1

    print("Saved image successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
