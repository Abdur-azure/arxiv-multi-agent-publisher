import http.server
import json
import re
import shutil
import socketserver
import subprocess
import threading
from pathlib import Path
import imageio_ffmpeg
from config import lite_llm, get_text_content


def _extract_json(raw: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
    try:
        return json.loads(cleaned)
    except Exception:
        return {}


def _generate_mechanism_spec(title: str, research_brief: str) -> dict:
    prompt = f"""Extract the system architecture for '{title}' as a strict JSON engineering spec for an Inkworks 3D drafting sheet.
Choose the single best `"topology"` from:
- "hub_spoke": multi-agent routers, MoE gating, relays, orchestrators, central controllers
- "feedback_loop": RLHF/DPO, self-reflection, iterative verifiers, RAG loops, closed-loop training
- "pyramid_funnel": token pruning, KV-cache compression, distillation, reranking/filtering
- "dual_tower": speculative decoding (draft vs target), teacher-student, client-server verification
- "pipeline": sequential compilers, linear inference pipelines, data ingestion

Return ONLY valid JSON with this exact schema (4 to 6 sequential stages):
{{
  "topology": "hub_spoke",
  "fig": "Fig. 01",
  "caption": "Short 5-word technical caption",
  "headline": "Short headline with <em>one key phrase</em> in em tags",
  "lede": "One crisp sentence summarizing the end-to-end mechanism.",
  "dwg": "ARX-3D-01",
  "stages": [
    {{
      "n": 1,
      "name": "2-3 Word Stage",
      "metric": "Exact latency/accuracy/cost or 'Core stage'",
      "mat": "steel"
    }}
  ],
  "phases": [
    {{
      "name": "Ingestion & Routing",
      "nick": "ingest",
      "list": "Ingest",
      "short": "INGEST",
      "key": "Input stage",
      "color": "blue",
      "text": "Two short sentences describing the initial stage of execution."
    }},
    {{
      "name": "Core Optimization",
      "nick": "core",
      "list": "Core",
      "short": "CORE",
      "key": "Core transform",
      "color": "amber",
      "text": "Two short sentences describing the primary algorithmic step."
    }},
    {{
      "name": "Verification & Output",
      "nick": "verify",
      "list": "Verify",
      "short": "VERIFY",
      "key": "Settlement",
      "color": "green",
      "text": "Two short sentences describing validation and final output."
    }}
  ]
}}
Use stage `mat` values from: ["steel", "alloy", "copper", "ceramic", "rubber", "valve"].
Use phase `color` values from: ["blue", "amber", "green", "red"].

RESEARCH BRIEF:
{research_brief[:3500]}
"""
    spec = _extract_json(get_text_content(lite_llm.invoke(prompt)))
    valid_topos = {"pipeline", "hub_spoke", "feedback_loop", "pyramid_funnel", "dual_tower"}
    if spec.get("topology") not in valid_topos:
        spec["topology"] = "pipeline"
    if not spec.get("stages") or len(spec["stages"]) < 2:
        spec = {
            "topology": "pipeline",
            "fig": "Fig. 01",
            "caption": "End-to-End System Architecture · Cutaway",
            "headline": f"How <em>{title[:36]}</em> processes data",
            "lede": "Sequential pipeline stages transforming raw inputs into verified outputs.",
            "dwg": "ARX-3D-01",
            "stages": [
                {"n": 1, "name": "Input Ingestion", "metric": "Stage 1", "mat": "steel"},
                {"n": 2, "name": "Core Engine", "metric": "Stage 2", "mat": "copper"},
                {"n": 3, "name": "Verification Gate", "metric": "Stage 3", "mat": "alloy"},
                {"n": 4, "name": "Final Output", "metric": "Stage 4", "mat": "ceramic"},
            ],
            "phases": [
                {"name": "Ingestion", "nick": "in", "list": "In", "short": "IN", "key": "Input", "color": "blue", "text": "Payload enters the pipeline and is normalized."},
                {"name": "Execution", "nick": "run", "list": "Run", "short": "RUN", "key": "Core", "color": "amber", "text": "Core algorithm transforms intermediate state."},
                {"name": "Settlement", "nick": "out", "list": "Out", "short": "OUT", "key": "Output", "color": "green", "text": "Constraints are verified and output is emitted."},
            ],
        }
    return spec

def _build_native_mechanism_js(safe_id: str, title: str, spec: dict) -> str:
    spec_json = json.dumps(spec)
    return f"""import {{ HUES, D2R }} from '../kit.js';

const SPEC = {spec_json};
const PALETTE = {{ blue: HUES.blue, amber: HUES.amber, green: HUES.green, red: HUES.red }};
const TOPO = SPEC.topology || 'pipeline';

export default {{
  id: 'arxiv_{safe_id}',
  meta: {{
    pageTitle: {json.dumps(title)},
    fig: SPEC.fig || 'Fig. 01',
    caption: SPEC.caption || 'System Architecture · Cutaway',
    title: SPEC.headline || 'System <em>Architecture</em> Pipeline',
    lede: SPEC.lede || 'End-to-end execution across sequential stages.',
    titleBlock: {{ title: {json.dumps(title[:32])}, dwg: SPEC.dwg || 'ARX-3D-01' }},
    alt: 'Interactive 3D Inkworks engineering sheet',
    layout: 'sheet',
  }},
  cycle: 360,
  start: 15,
  phases: (SPEC.phases || []).map((p) => ({{
    name: p.name,
    nick: p.nick,
    list: p.list,
    short: p.short,
    key: p.key,
    color: PALETTE[p.color] || HUES.blue,
    text: p.text,
  }})),
  instances: {{ count: 1, label: 'System', short: 'Sys', offset: [0] }},
  driver: {{
    inputLabel: 'Throughput',
    inputHint: 'Adjust pipeline execution rate.',
    input: 0.35,
    target: (x) => 12 + 24 * x,
    inputFormat: (x) => `${{Math.round(12 + 24 * x)}} req/s`,
    inertia: 2.0,
    degPerSec: (rate) => (rate / 60) * 360,
  }},
  speeds: [8, 4, 2, 1],
  speed: 4,
  gauge: {{ max: 40, red: 34, minor: 5, major: 10, label: 'RATE', unit: 'req/s', value: (s) => s.rate, readout: (v) => Math.round(v) }},
  chart: {{ label: 'Execution cycle', note: 'Drag scrubber or press Space to step stages.', markers: [] }},
  layers: [{{ key: 'housing', label: 'Frame', on: true }}],
  view: {{
    target: [0, 0.4, 0],
    dir: TOPO === 'hub_spoke' || TOPO === 'feedback_loop' ? [2.4, 3.4, 4.6] : [1.6, 2.3, 5.2],
    radius: 3.6,
    minDist: 4,
    maxDist: 28,
    box: [[-4.4, -1.0, -2.6], [4.4, 2.0, 2.6]],
  }},
  build(kit) {{
    const {{ THREE, part, ghost, stream, inkRing, gearGeometry, flash, M, scene }} = kit;
    const root = new THREE.Group();
    scene.add(root);

    const stages = SPEC.stages || [];
    const n = Math.max(2, stages.length);
    const blocks = [];
    const baseYs = [];
    const frameGroup = new THREE.Group();
    root.add(frameGroup);

    let flowPrimary = null;
    let flowSecondary = null;
    let rotorGear = null;
    let sparkSprite = null;

    if (TOPO === 'hub_spoke') {{
      const ring = inkRing(2.45, 0.05);
      frameGroup.add(ring);
      const gearGeo = gearGeometry(0.68, 12, 0.35).rotateX(Math.PI / 2);
      rotorGear = part(gearGeo, M.copper);
      rotorGear.position.set(0, 0.35, 0);
      root.add(rotorGear);

      const spokePts = [];
      stages.forEach((st, idx) => {{
        const mat = M[st.mat] || M.steel;
        if (idx === 0) {{
          const hubCap = part(new THREE.CylinderGeometry(0.55, 0.65, 0.65, 24), mat);
          hubCap.position.set(0, 0.72, 0);
          root.add(hubCap);
          blocks.push(hubCap);
          baseYs.push(0.72);
          spokePts.push(new THREE.Vector3(0, 0.9, 0));
        }} else {{
          const ang = ((idx - 1) / Math.max(1, n - 1)) * Math.PI * 2;
          const r = 2.45;
          const x = Math.cos(ang) * r;
          const z = Math.sin(ang) * r;
          const node = part(new THREE.BoxGeometry(0.95, 0.68, 0.85), mat);
          node.position.set(x, 0.34, z);
          node.lookAt(0, 0.34, 0);
          root.add(node);
          blocks.push(node);
          baseYs.push(0.34);
          spokePts.push(new THREE.Vector3(x, 0.78, z), new THREE.Vector3(0, 0.9, 0));
        }}
      }});
      flowPrimary = stream(spokePts, HUES.blue, {{ count: 18, size: 0.09, parent: root }});

    }} else if (TOPO === 'feedback_loop') {{
      const ringOuter = inkRing(2.35, 0.05);
      const ringInner = inkRing(1.55, 0.05);
      frameGroup.add(ringOuter, ringInner);

      const loopPts = [];
      stages.forEach((st, idx) => {{
        const ang = (idx / n) * Math.PI * 2 - Math.PI / 2;
        const r = 1.95;
        const x = Math.cos(ang) * r;
        const z = Math.sin(ang) * r;
        const mat = M[st.mat] || M.steel;
        const node = part(new THREE.CylinderGeometry(0.48, 0.54, 0.68, 20), mat);
        node.position.set(x, 0.34, z);
        root.add(node);
        blocks.push(node);
        baseYs.push(0.34);
        loopPts.push(new THREE.Vector3(x, 0.8, z));
      }});
      loopPts.push(loopPts[0].clone());
      flowPrimary = stream(loopPts, HUES.green, {{ count: 16, size: 0.09, parent: root }});

      const feedbackArc = [
        loopPts[n - 1].clone(),
        new THREE.Vector3(0, 1.85, 0),
        loopPts[0].clone(),
      ];
      flowSecondary = stream(feedbackArc, HUES.red, {{ count: 8, size: 0.08, parent: root }});

    }} else if (TOPO === 'pyramid_funnel') {{
      const spacing = Math.min(2.0, 6.8 / (n - 1));
      const startX = -((n - 1) * spacing) / 2;
      const shell = ghost(new THREE.CylinderGeometry(0.65, 1.45, (n - 1) * spacing + 1.8, 4).rotateZ(Math.PI / 2));
      shell.position.set(0, 0.55, 0);
      frameGroup.add(shell);

      const pts = [];
      stages.forEach((st, idx) => {{
        const ratio = 1 - (idx / Math.max(1, n - 1)) * 0.55;
        const x = startX + idx * spacing;
        const h = 1.25 * ratio;
        const d = 1.65 * ratio;
        const mat = M[st.mat] || M.steel;
        const mesh = part(new THREE.BoxGeometry(0.95, h, d), mat);
        mesh.position.set(x, h / 2, 0);
        root.add(mesh);
        blocks.push(mesh);
        baseYs.push(h / 2);
        pts.push(new THREE.Vector3(x, h + 0.18, 0));
      }});
      flowPrimary = stream(pts, HUES.amber, {{ count: 15, size: 0.09, parent: root }});

    }} else if (TOPO === 'dual_tower') {{
      const railA = ghost(new THREE.BoxGeometry(6.4, 0.9, 0.85));
      railA.position.set(0, 0.45, -0.95);
      const railB = ghost(new THREE.BoxGeometry(6.4, 0.9, 0.85));
      railB.position.set(0, 0.45, 0.95);
      frameGroup.add(railA, railB);

      const cols = Math.ceil(n / 2);
      const spacing = cols > 1 ? 5.0 / (cols - 1) : 0;
      const startX = cols > 1 ? -2.5 : 0;
      const ptsFast = [];
      const ptsVerify = [];

      stages.forEach((st, idx) => {{
        const isTopLane = idx % 2 === 0;
        const col = Math.floor(idx / 2);
        const x = startX + col * spacing;
        const z = isTopLane ? -0.95 : 0.95;
        const mat = M[st.mat] || M.steel;
        const mesh = part(new THREE.BoxGeometry(1.05, 0.68, 0.72), mat);
        mesh.position.set(x, 0.34, z);
        root.add(mesh);
        blocks.push(mesh);
        baseYs.push(0.34);
        if (isTopLane) ptsFast.push(new THREE.Vector3(x, 0.82, z));
        else ptsVerify.push(new THREE.Vector3(x, 0.82, z));
      }});
      if (ptsFast.length >= 2) flowPrimary = stream(ptsFast, HUES.blue, {{ count: 10, size: 0.08, parent: root }});
      if (ptsVerify.length >= 2) flowSecondary = stream(ptsVerify, HUES.green, {{ count: 10, size: 0.08, parent: root }});
      sparkSprite = flash(0.55);
      sparkSprite.position.set(0, 0.85, 0);
      root.add(sparkSprite);

    }} else {{
      const spacing = Math.min(2.1, 7.2 / (n - 1));
      const startX = -((n - 1) * spacing) / 2;
      const bus = ghost(new THREE.BoxGeometry((n - 1) * spacing + 2.2, 1.35, 1.55));
      bus.position.set(0, 0.25, 0);
      frameGroup.add(bus);

      const pts = [];
      stages.forEach((st, idx) => {{
        const x = startX + idx * spacing;
        const mat = M[st.mat] || M.steel;
        const mesh = part(new THREE.BoxGeometry(1.15, 0.72, 0.95), mat);
        mesh.position.set(x, 0.25, 0);
        root.add(mesh);
        blocks.push(mesh);
        baseYs.push(0.25);
        pts.push(new THREE.Vector3(x, 0.72, 0));
      }});
      flowPrimary = stream(pts, HUES.blue, {{ count: 14, size: 0.09, parent: root }});
    }}

    let lastTheta = 0;

    function pose(theta) {{
      const dTheta = theta - lastTheta;
      lastTheta = theta;
      if (flowPrimary) flowPrimary.advance(dTheta / 360);
      if (flowSecondary) flowSecondary.advance(dTheta / 360);
      if (rotorGear) rotorGear.rotation.y = theta * D2R;

      const norm = (((theta % 360) + 360) % 360) / 360;
      const activeIdx = Math.min(n - 1, Math.floor(norm * n));
      blocks.forEach((b, idx) => {{
        const active = idx === activeIdx;
        b.position.y = baseYs[idx] + (active ? 0.16 : 0.0);
        b.scale.setScalar(active ? 1.09 : 1.0);
      }});

      if (sparkSprite) {{
        const pulse = Math.max(0, Math.sin(norm * Math.PI * n));
        sparkSprite.scale.setScalar(0.25 + pulse * 0.55);
      }}
    }}

    return {{
      root,
      pose,
      setLayer(key, on) {{ if (key === 'housing') frameGroup.visible = on; }},
      callouts: stages.map((st, idx) => ({{
        n: st.n || idx + 1,
        name: st.name,
        at: (v) => blocks[idx].localToWorld(v.set(0, 0.34, 0.35)),
      }})),
      readouts: stages.map((st, idx) => ({{
        label: `0${{idx + 1}} ${{st.name}}`,
        value: ({{ phi }}) => {{
          const activeIdx = Math.min(n - 1, Math.floor((phi / 360) * n));
          return activeIdx === idx ? {{ text: st.metric, cls: 'on' }} : st.metric;
        }},
      }})),
    }};
  }},
}};
"""

class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def _record_inkworks_mp4(sheet_dir: Path, mech_id: str, out_mp4: Path, work_dir: Path) -> bool:
    """Records a crisp 1600x900 MP4 clip after WebGL finishes initializing, trimming any blank startup frames."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False

    try:
        work_dir.mkdir(parents=True, exist_ok=True)
        handler = lambda *a, **kw: _QuietHandler(*a, directory=str(sheet_dir), **kw)
        httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        url = f"http://127.0.0.1:{port}/index.html?m={mech_id}"
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl"],
            )
            context = browser.new_context(
                viewport={"width": 1600, "height": 900},
                device_scale_factor=1.5,
                record_video_dir=str(work_dir),
                record_video_size={"width": 1600, "height": 900},
            )
            page = context.new_page()
            t0 = page.evaluate("() => performance.now()")
            page.goto(url, wait_until="networkidle", timeout=20000)
            page.wait_for_selector("canvas", timeout=15000)
            page.wait_for_timeout(1500)
            trim_sec = max(0.0, (page.evaluate("() => performance.now()") - t0) / 1000.0)
            page.wait_for_timeout(8000)
            video_path = Path(page.video.path())
            context.close()
            browser.close()

        httpd.shutdown()
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-ss", f"{trim_sec:.2f}",
                "-i", str(video_path),
                "-c:v", "libx264",
                "-crf", "18",
                "-preset", "medium",
                "-pix_fmt", "yuv420p",
                "-an", str(out_mp4),
            ],
            capture_output=True,
        )
        shutil.rmtree(work_dir, ignore_errors=True)
        return out_mp4.exists()
    except Exception as err:
        print(f"⚠️ [Inkworks MP4] Recording failed: {err}", flush=True)
        shutil.rmtree(work_dir, ignore_errors=True)
        return False


def generate_inkworks_sheet(safe_id: str, title: str, research_brief: str) -> dict[str, str | None]:
    """
    Scaffolds a native Inkworks 3D engineering sheet from templates/inkworks/kit/ into
    publish/assets/sheet_<safe_id>/ and optionally records publish/assets/inkworks_<safe_id>.mp4.
    """
    kit_src = Path("templates") / "inkworks" / "kit"
    out_dir = Path("publish") / "assets"
    sheet_dir = out_dir / f"sheet_{safe_id}"
    mp4_file = out_dir / f"inkworks_{safe_id}.mp4"
    mech_id = f"arxiv_{safe_id}"

    try:
        if not kit_src.exists():
            raise FileNotFoundError("templates/inkworks/kit not found")

        if sheet_dir.exists():
            shutil.rmtree(sheet_dir)
        shutil.copytree(kit_src, sheet_dir, ignore=shutil.ignore_patterns("tools"))

        spec = _generate_mechanism_spec(title, research_brief)
        topo = spec.get("topology", "pipeline")
        mech_file = sheet_dir / "js" / "mechanisms" / f"{mech_id}.js"
        mech_file.write_text(_build_native_mechanism_js(safe_id, title, spec), encoding="utf-8")

        idx_html = sheet_dir / "index.html"
        if idx_html.exists():
            txt = idx_html.read_text(encoding="utf-8")
            txt = txt.replace("starter", mech_id)
            idx_html.write_text(txt, encoding="utf-8")

        print(f"📐 [Inkworks] Generated native 3D sheet ({topo}): publish/assets/sheet_{safe_id}/index.html", flush=True)

        has_mp4 = _record_inkworks_mp4(sheet_dir, mech_id, mp4_file, out_dir / f"_ink_tmp_{safe_id}")
        if has_mp4:
            print(f"🎬 [Inkworks] Recorded 1600x900 comparison video: publish/assets/inkworks_{safe_id}.mp4", flush=True)

        return {
            "sheet_html": f"assets/sheet_{safe_id}/index.html?m={mech_id}",
            "sheet_mp4": f"assets/inkworks_{safe_id}.mp4" if has_mp4 else None,
        }
    except Exception as e:
        print(f"⚠️ [Inkworks] Generation skipped due to error: {e}", flush=True)
        return {"sheet_html": None, "sheet_mp4": None}
