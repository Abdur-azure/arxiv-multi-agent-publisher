import os
import re
import json
import subprocess
import shutil
from pathlib import Path
from config import lite_llm, get_text_content

TINYCHARTS_DIR = Path("vendor/tinycharts/tinycharts")

def _find_bun() -> str:
    bun = shutil.which("bun")
    if bun:
        return bun
    default_bun = Path.home() / ".bun" / "bin" / "bun.exe"
    if default_bun.exists():
        return str(default_bun)
    raise FileNotFoundError("Bun executable not found in PATH or ~/.bun/bin/bun.exe")


def _find_chromium_browser() -> str:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    raise FileNotFoundError("Neither Chrome nor Edge was found. Install Chrome or set CHROME env var.")


def _run_tinychart_build(js_path: Path, out_png: Path) -> Path:
    html_path = js_path.with_suffix(".html")
    env = os.environ.copy()
    env["CHROME"] = env.get("CHROME") or _find_chromium_browser()

    subprocess.run(
        [_find_bun(), str(TINYCHARTS_DIR / "build/build.mjs"), str(js_path), "-o", str(html_path)],
        check=True,
        env=env,
    )
    subprocess.run(
        [_find_bun(), str(TINYCHARTS_DIR / "build/export.mjs"), str(html_path), "--png", "-o", str(out_png.parent)],
        check=True,
        env=env,
    )

    js_path.unlink(missing_ok=True)
    html_path.unlink(missing_ok=True)
    return out_png


def render_benchmark_tinychart(chart_data: dict, output_png_path: str | Path) -> Path:
    """Renders 3D isometric benchmark comparison bars in tinycharts style (0 LLM calls)."""
    out_png = Path(output_png_path)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    js_path = out_png.parent / f"{out_png.stem}.js"

    title = chart_data.get("title", "Benchmark Comparison")
    metric = chart_data.get("metric", "Score")
    labels = chart_data.get("labels", [])
    values = [float(v) for v in chart_data.get("values", [])]

    max_val = max(values) if values else 100
    items = []
    for i, (lbl, val) in enumerate(zip(labels, values)):
        bar_h = max(14, int((val / max_val) * 180))
        items.append({
            "label": str(lbl)[:16],
            "val": f"{val:g}",
            "h": bar_h,
            "winner": (i == len(values) - 1),
        })

    js_code = f"""const SIZE = [1200, 720];
const ABOUT = {json.dumps(f"{title} ({metric})")};
const BARS = {json.dumps(items)};
let AT = 'overview';

function draw(seed) {{
  begin(seed);
  OX = 600; OY = 0;

  const count = BARS.length;
  const gap = Math.min(200, Math.floor(820 / Math.max(1, count)));
  const startX = 600 - ((count - 1) * gap) / 2;
  const baseY = 540;

  _text(600, 140, {json.dumps(title)}, {{ size: 28, anchor: 'middle' }});
  _text(600, 178, {json.dumps(f"Metric: {metric}")}, {{ size: 17, col: LEAD, anchor: 'middle' }});

  line([[startX - 105, baseY + 26], [startX + (count - 1) * gap + 105, baseY + 26]], {{ w: 1.6, col: INK }});

  group('data-state="overview"', () => {{
    BARS.forEach((b, idx) => {{
      const cx = startX + idx * gap;
      OX = cx;
      OY = baseY;

      const topCol = b.winner ? PAL.brick : PAL.sky;
      const leftCol = b.winner ? '#a63a24' : '#5b82a6';
      box(-38, -24, 0, 76, 48, b.h, {{ top: topCol, left: leftCol, marks: false }});

      OX = 600;
      OY = 0;

      _text(cx, baseY - b.h - 36, b.val, {{ size: 20, anchor: 'middle', col: b.winner ? PAL.brick : INK }});
      _text(cx, baseY + 62, b.label, {{ size: 17, anchor: 'middle', col: INK }});
    }});
  }});

  return finish();
}}

function init(ctx) {{
  const refresh = () => {{ draw(1); ctx.state(AT); }};
  ctx.hint('Benchmark comparison');
  refresh();
  return {{
    goto(id) {{ AT = id; refresh(); }},
    story: ['overview'],
  }};
}}
"""
    js_path.write_text(js_code, encoding="utf-8")
    return _run_tinychart_build(js_path, out_png)


def render_arch_tinychart(arch_data: dict, output_png_path: str | Path) -> Path:
    """Renders a hand-drawn tinycharts system pipeline diagram (0 LLM calls)."""
    out_png = Path(output_png_path)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    js_path = out_png.parent / f"{out_png.stem}.js"

    title = arch_data.get("title", "System Architecture")
    steps = arch_data.get("steps", [])[:5]

    js_code = f"""const SIZE = [1200, 720];
const ABOUT = {json.dumps(title)};
const STEPS = {json.dumps(steps)};
let AT = 'overview';

function draw(seed) {{
  begin(seed);
  OX = 650; OY = 0;

  _text(650, 120, {json.dumps(title)}, {{ size: 26, anchor: 'middle' }});

  const n = STEPS.length;
  const boxW = 200;
  const boxH = 110;
  const gap = Math.min(245, Math.floor(1100 / Math.max(1, n)));
  const startX = 650 - ((n - 1) * gap) / 2;
  const cy = 350;

  group('data-state="overview"', () => {{
    STEPS.forEach((s, i) => {{
      const cx = startX + i * gap;
      const isHighlight = (i === Math.floor(n / 2));
      const fillCol = isHighlight ? '#fdf2ee' : '#fffdf6';
      const strokeCol = isHighlight ? PAL.brick : INK;

      out.push(`<rect x="${{cx - boxW / 2}}" y="${{cy - boxH / 2}}" width="${{boxW}}" height="${{boxH}}" rx="10" fill="${{fillCol}}" stroke="${{strokeCol}}" stroke-width="1.8"/>`);
      _text(cx, cy - 10, String(s.name || '').slice(0, 20), {{ size: 16, anchor: 'middle', col: strokeCol }});
      _text(cx, cy + 18, String(s.note || '').slice(0, 26), {{ size: 12, anchor: 'middle', col: LEAD }});

      if (i < n - 1) {{
        const x1 = cx + boxW / 2 + 6;
        const x2 = cx + gap - boxW / 2 - 6;
        flowArrow([[x1, cy], [x2, cy]], {{ w: 1.5, col: INK }});
      }}
    }});
  }});

  return finish();
}}

function init(ctx) {{
  const refresh = () => {{ draw(1); ctx.state(AT); }};
  ctx.hint('Architecture flow');
  refresh();
  return {{
    goto(id) {{ AT = id; refresh(); }},
    story: ['overview'],
  }};
}}
"""
    js_path.write_text(js_code, encoding="utf-8")
    return _run_tinychart_build(js_path, out_png)


def generate_and_inject_visuals(safe_id: str, title: str, research_brief: str, draft: str) -> str:
    """
    Single LLM call extracts both benchmark chart data and architecture pipeline steps,
    renders both via tinycharts into publish/assets/, and injects markdown links into draft.
    """
    prompt = f"""Extract structured visual specs from this research brief for two figures:
1. 'chart': Primary quantitative benchmark comparison (3-5 bars, putting the proposed/main method last).
2. 'arch': End-to-end system pipeline (3-5 sequential stages).

Return ONLY valid JSON (no markdown fences):
{{
  "chart": {{
    "title": "Short benchmark title (max 48 chars)",
    "metric": "Unit/metric (e.g., Pass@1 %, Latency ms)",
    "labels": ["Baseline A", "Baseline B", "Proposed"],
    "values": [41.2, 47.8, 55.4]
  }},
  "arch": {{
    "title": "Short system architecture title (max 48 chars)",
    "steps": [
      {{"name": "1. Input", "note": "Raw query / context"}},
      {{"name": "2. Core Engine", "note": "Key proposed mechanism"}},
      {{"name": "3. Output", "note": "Verified response"}}
    ]
  }}
}}

Paper Title: {title}
Research Brief:
{research_brief[:5500]}
"""
    try:
        resp = lite_llm.invoke(prompt)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", get_text_content(resp).strip(), flags=re.MULTILINE).strip()
        spec = json.loads(raw)
    except Exception as e:
        print(f"⚠️ [Visuals] Spec extraction failed, skipping visual injection: {e}", flush=True)
        return draft

    assets_dir = Path("publish/assets")
    assets_dir.mkdir(parents=True, exist_ok=True)

    # 1. Render Benchmark Chart
    chart_rel = f"assets/chart_{safe_id}.png"
    chart_spec = spec.get("chart", {})
    if chart_spec.get("labels") and chart_spec.get("values"):
        try:
            render_benchmark_tinychart(chart_spec, Path("publish") / chart_rel)
            chart_md = f"![{chart_spec.get('title', 'Benchmark Comparison')}]({chart_rel})"
            if "[CHART: benchmarks]" in draft:
                draft = draft.replace("[CHART: benchmarks]", chart_md)
            elif chart_rel not in draft:
                draft += f"\n\n{chart_md}"
        except Exception as e:
            print(f"⚠️ [Visuals] Benchmark tinychart failed: {e}", flush=True)

    # 2. Render Architecture Flow Diagram
    arch_rel = f"assets/arch_{safe_id}.png"
    arch_spec = spec.get("arch", {})
    if arch_spec.get("steps"):
        try:
            render_arch_tinychart(arch_spec, Path("publish") / arch_rel)
            arch_md = f"![{arch_spec.get('title', 'System Architecture')}]({arch_rel})"
            if "[DIAGRAM: architecture]" in draft:
                draft = draft.replace("[DIAGRAM: architecture]", arch_md)
            elif arch_rel not in draft:
                draft += f"\n\n{arch_md}"
        except Exception as e:
            print(f"⚠️ [Visuals] Architecture tinychart failed: {e}", flush=True)

    return draft


if __name__ == "__main__":
    # Zero-API-call local smoke test for both chart and architecture diagram
    render_benchmark_tinychart(
        {
            "title": "Latency Comparison Across Inference Engines",
            "metric": "Tokens / Sec",
            "labels": ["vLLM", "TGI", "TensorRT-LLM", "Our Runtime"],
            "values": [42, 38, 65, 94],
        },
        "publish/test_assets/smoke_chart.png",
    )
    render_arch_tinychart(
        {
            "title": "Speculative Decoding Pipeline",
            "steps": [
                {"name": "1. Draft Model", "note": "Fast 1B token proposals"},
                {"name": "2. Tree Verifier", "note": "Parallel target check"},
                {"name": "3. KV Commit", "note": "Accept valid prefix"},
            ],
        },
        "publish/test_assets/smoke_arch.png",
    )
    print("Both smoke_chart.png and smoke_arch.png generated cleanly!")

