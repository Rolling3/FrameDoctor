"""One self-contained HTML report: Arabic, right to left, no external files.

Every text that comes from a capture (process names, notes, labels) is
escaped; chart data travels as JSON inside a ``<script type="application/json">``
block with ``<`` escaped, and the page script inserts it with ``textContent``
only. The chart is drawn as SVG on the server side so it reads without
script; the script only adds the crosshair and tooltip.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from html import escape

from framedoctor import __version__
from framedoctor.application.report import ReportModel, ReportRun
from framedoctor.domain.comparison import Comparison, Verdict
from framedoctor.presentation.terminal import for_terminal

WIDTH, HEIGHT = 960, 320
LEFT, RIGHT, TOP, BOTTOM = 56, 16, 16, 36
MAX_EVENTS = 50
KIND_AR = {"spike": "قفزة", "dip": "هبوط"}
VERDICT_AR = {
    Verdict.BETTER: ("good", "✓", "أفضل"),
    Verdict.WORSE: ("critical", "✗", "أسوأ"),
    Verdict.UNCLEAR: ("muted", "≈", "غير واضح"),
    Verdict.SINGLE_RUN: ("muted", "•", "تشغيل واحد"),  # not "?": next to the Arabic word it reads as a broken glyph
}

CSS = """
.fd { color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axis: #c3c2b7; --ring: rgba(11,11,11,0.10);
  --after: #2a78d6; --before: #eb6834; --good: #006300; --critical: #d03b3b; }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) .fd { color-scheme: dark;
  --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781;
  --grid: #2c2c2a; --axis: #383835; --ring: rgba(255,255,255,0.10);
  --after: #3987e5; --before: #d95926; --good: #0ca30c; --critical: #e66767; } }
:root[data-theme="dark"] .fd { color-scheme: dark;
  --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781;
  --grid: #2c2c2a; --axis: #383835; --ring: rgba(255,255,255,0.10);
  --after: #3987e5; --before: #d95926; --good: #0ca30c; --critical: #e66767; }
body { margin: 0; background: var(--page); }
.fd { background: var(--page); color: var(--ink); font: 15px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif;
  max-width: 1040px; margin: 0 auto; padding: 24px 16px 48px; }
.fd h1 { font-size: 22px; font-weight: 600; margin: 0 0 4px; }
.fd h2 { font-size: 17px; font-weight: 600; margin: 32px 0 12px; }
.fd .sub { color: var(--ink-2); margin: 0 0 16px; }
.fd .card { background: var(--surface); border: 1px solid var(--ring); border-radius: 12px; padding: 16px; }
.fd .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; }
.fd .tile .label { color: var(--ink-2); font-size: 13px; }
.fd .tile .value { font-size: 24px; font-weight: 600; }
.fd .tile .unit { color: var(--muted); font-size: 13px; margin-inline-start: 4px; }
.fd table { width: 100%; border-collapse: collapse; font-size: 14px; }
.fd .scroll { overflow-x: auto; }
.fd th { text-align: start; color: var(--ink-2); font-weight: 600; border-bottom: 1px solid var(--axis); padding: 6px 8px; }
.fd td { border-bottom: 1px solid var(--grid); padding: 6px 8px; vertical-align: top; }
.fd td.num, .fd th.num { font-variant-numeric: tabular-nums; white-space: nowrap; text-align: right; }
.fd td.num { direction: ltr; }
.fd .status { white-space: nowrap; font-weight: 600; }
.fd .status.good { color: var(--good); } .fd .status.critical { color: var(--critical); }
.fd .status.muted { color: var(--muted); }
.fd .legend { display: flex; gap: 16px; color: var(--ink-2); font-size: 13px; margin-bottom: 8px; flex-wrap: wrap; }
.fd .key { display: inline-block; width: 16px; height: 2px; vertical-align: middle; margin-inline-end: 6px; }
.fd .chart { position: relative; direction: ltr; }
.fd .chart svg { width: 100%; height: auto; display: block; }
.fd .chart svg:focus { outline: 2px solid var(--after); outline-offset: 2px; }
.fd .tip { position: absolute; pointer-events: none; background: var(--surface); border: 1px solid var(--ring);
  border-radius: 8px; padding: 6px 10px; font-size: 13px; display: none; white-space: nowrap; direction: rtl;
  box-shadow: 0 2px 8px rgba(0,0,0,0.12); }
.fd .tip .row { display: flex; align-items: center; gap: 6px; }
.fd .tip b { font-weight: 600; }
.fd .note { color: var(--ink-2); font-size: 13px; }
.fd ul.notes { margin: 8px 0 0; padding-inline-start: 20px; color: var(--ink-2); font-size: 13px; }
.fd details summary { cursor: pointer; color: var(--ink-2); margin-top: 12px; }
.fd .warn { border-inline-start: 3px solid var(--critical); padding-inline-start: 10px; margin: 8px 0; }
.fd h1, .fd h2, .fd td, .fd summary, .fd .legend span { overflow-wrap: anywhere; }
"""

SCRIPT = """
(function () {
  var data = JSON.parse(document.getElementById('fd-data').textContent);
  var svg = document.getElementById('fd-chart');
  if (!svg || !data.series.length) return;
  var tip = document.getElementById('fd-tip');
  var cross = document.getElementById('fd-cross');
  var box = data.box, xs = data.xmax, ys = data.ymax;
  function px(t) { return box.left + (t / xs) * (box.width - box.left - box.right); }
  function nearest(points, t) {
    var lo = 0, hi = points.length - 1;
    while (hi - lo > 1) { var mid = (lo + hi) >> 1; if (points[mid][0] < t) lo = mid; else hi = mid; }
    return Math.abs(points[lo][0] - t) <= Math.abs(points[hi][0] - t) ? points[lo] : points[hi];
  }
  var position = 0;
  function show(t) {
    t = Math.max(0, Math.min(xs, t)); position = t;
    var x = px(t);
    cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.style.display = '';
    while (tip.firstChild) tip.removeChild(tip.firstChild);
    var head = document.createElement('div'); head.className = 'note';
    head.textContent = t.toFixed(2) + ' s'; tip.appendChild(head);
    data.series.forEach(function (s) {
      if (!s.points.length) return;
      var p = nearest(s.points, t);
      var row = document.createElement('div'); row.className = 'row';
      var key = document.createElement('span'); key.className = 'key'; key.style.background = s.color;
      var value = document.createElement('b'); value.textContent = p[1].toFixed(2) + ' ms';
      var name = document.createElement('span'); name.className = 'note'; name.textContent = s.label;
      row.appendChild(key); row.appendChild(value); row.appendChild(name); tip.appendChild(row);
    });
    tip.style.display = 'block';
    var rect = svg.getBoundingClientRect(), scale = rect.width / box.width;
    var left = x * scale + 12;
    if (left + tip.offsetWidth > rect.width) left = x * scale - tip.offsetWidth - 12;
    tip.style.left = left + 'px'; tip.style.top = '8px';
  }
  function hide() { tip.style.display = 'none'; cross.style.display = 'none'; }
  svg.addEventListener('pointermove', function (e) {
    var rect = svg.getBoundingClientRect(), scale = box.width / rect.width;
    var x = (e.clientX - rect.left) * scale;
    show((x - box.left) / (box.width - box.left - box.right) * xs);
  });
  svg.addEventListener('pointerleave', hide);
  svg.addEventListener('focus', function () { show(position); });
  svg.addEventListener('blur', hide);
  svg.addEventListener('keydown', function (e) {
    var step = xs / 100;
    if (e.key === 'ArrowRight') { show(position + step); e.preventDefault(); }
    if (e.key === 'ArrowLeft') { show(position - step); e.preventDefault(); }
  });
})();
"""


def _text(value: str) -> str:
    """Text from a capture or a folder name: user name masked, control and direction characters shown as
    escapes, then HTML-escaped."""
    return escape(for_terminal(value))


def _num(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}"


def nice_ceiling(value: float) -> float:
    """A round axis maximum at or above ``value`` (1, 2, 2.5, 5 times a power of ten)."""
    if value <= 0 or not math.isfinite(value):
        return 1.0
    power = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * power:
            return step * power
    return 10 * power


def nice_step(maximum: float, target: int) -> float:
    """A round tick step (1, 2, 2.5 or 5 times a power of ten) giving about target steps."""
    raw = maximum / target if maximum > 0 else 1.0
    power = 10 ** math.floor(math.log10(raw))
    for multiple in (1, 2, 2.5, 5, 10):
        if raw <= multiple * power:
            return multiple * power
    return 10 * power


def _ticks(maximum: float, target: int = 4) -> list[float]:
    step = nice_step(maximum, target)
    return [round(i * step, 10) for i in range(int(maximum / step + 1e-9) + 1)]


def _tick_label(value: float) -> str:
    return f"{value:g}" if value < 10 else f"{value:,.0f}"


def _chart_series(model: ReportModel) -> list[tuple[str, str, ReportRun]]:
    """(label, colour variable, run): the first before run and the first after run."""
    series = []
    if model.before:
        series.append((f"قبل: {model.before[0].label}", "var(--before)", model.before[0]))
        series.append((f"بعد: {model.runs[0].label}", "var(--after)", model.runs[0]))
    else:
        series.append((model.runs[0].label, "var(--after)", model.runs[0]))
    return series


def render_chart(model: ReportModel) -> tuple[str, dict[str, object]]:
    series = _chart_series(model)
    xmax = max((r.series[-1][0] for _, _, r in series if r.series), default=1.0) or 1.0
    ymax = nice_ceiling(max((ms for _, _, r in series for _, ms in r.series), default=1.0))
    plot_w, plot_h = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM

    def x(t: float) -> float:
        return LEFT + t / xmax * plot_w

    def y(ms: float) -> float:
        return TOP + plot_h - min(ms, ymax) / ymax * plot_h

    parts = [f'<svg id="fd-chart" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" tabindex="0" '
             f'aria-label="زمن الإطار عبر الالتقاط بالملي ثانية">']
    for tick in _ticks(ymax):
        ty = y(tick)
        parts.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{ty:.1f}" y2="{ty:.1f}" stroke="var(--grid)" '
                     f'stroke-width="1"/>')
        parts.append(f'<text x="{LEFT - 8}" y="{ty + 4:.1f}" text-anchor="end" font-size="12" '
                     f'fill="var(--muted)">{escape(_tick_label(tick))}</text>')
    for tick in _ticks(xmax, 6):
        tx = x(tick)
        parts.append(f'<text x="{tx:.1f}" y="{HEIGHT - 12}" text-anchor="middle" font-size="12" '
                     f'fill="var(--muted)">{escape(_tick_label(tick))} s</text>')
    parts.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{TOP + plot_h}" y2="{TOP + plot_h}" '
                 f'stroke="var(--axis)" stroke-width="1"/>')
    parts.append(f'<text x="{LEFT - 8}" y="{TOP - 4}" text-anchor="end" font-size="12" fill="var(--muted)">ms</text>')
    for _, color, run in series:
        if not run.series:
            continue
        points = " ".join(f"{x(t):.1f},{y(ms):.1f}" for t, ms in run.series)
        parts.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2" '
                     f'stroke-linejoin="round" stroke-linecap="round"/>')
        for event in run.events:
            if event.kind == "spike":
                parts.append(f'<circle cx="{x(event.peak_s):.1f}" cy="{y(event.peak_ms):.1f}" r="4" fill="{color}" '
                             f'stroke="var(--surface)" stroke-width="2"/>')
    parts.append(f'<line id="fd-cross" x1="0" x2="0" y1="{TOP}" y2="{TOP + plot_h}" stroke="var(--ink-2)" '
                 'stroke-width="1" style="display:none"/>')
    parts.append("</svg>")
    data = {
        "box": {"left": LEFT, "right": RIGHT, "width": WIDTH},
        "xmax": xmax,
        "ymax": ymax,
        "series": [{"label": for_terminal(label), "color": color, "points": [[round(t, 4), round(ms, 3)] for t, ms in run.series]}
                   for label, color, run in series],
    }
    return "".join(parts), data


def _tiles(run: ReportRun) -> str:
    stats = run.stats
    tiles = [
        ("متوسط الإطارات", _num(stats.avg_fps), "FPS"),
        ("أدنى 1%", _num(stats.low_1pct_fps), "FPS"),
        ("أدنى 0.1%", _num(stats.low_01pct_fps), "FPS"),
        ("زمن الإطار p99", _num(stats.percentiles_ms.get(99.0, stats.max_frame_time_ms), 2), "ms"),
        ("أطول إطار", _num(stats.max_frame_time_ms, 2), "ms"),
        ("القفزات", str(run.spikes), ""),
        ("الهبوط", str(run.dips), ""),
        ("حدّ الإطارات", escape(run.frame_cap or "لم يُكتشف"), ""),
    ]
    cells = "".join(
        f'<div class="card tile"><div class="label">{label}</div><div class="value">{value}'
        f'<span class="unit">{unit}</span></div></div>'
        for label, value, unit in tiles
    )
    return f'<div class="tiles">{cells}</div>'


def _metric_value(value: float, unit: str) -> str:
    return _num(value, 2 if unit == "ms" else (0 if unit == "" else 1))


def signed_pct(pct: float) -> str:
    """A change in percent with its sign; one that rounds to nothing is "0.0%", never "-0.0%" or "+0.0%"."""
    shown = round(pct, 1)
    return "0.0%" if shown == 0 else f"{shown:+.1f}%"


def render_comparison(comparison: Comparison) -> str:
    rows = []
    for item in comparison.metrics:
        css, icon, word = VERDICT_AR[item.verdict]
        change = "—" if item.change_pct is None else signed_pct(item.change_pct)
        before = " / ".join(_metric_value(v, item.metric.unit) for v in item.before)
        after = " / ".join(_metric_value(v, item.metric.unit) for v in item.after)
        rows.append(
            f"<tr><td>{escape(item.metric.label_ar)} <span class='note'>{escape(item.metric.unit)}</span></td>"
            f"<td class='num'>{_metric_value(item.before_mean, item.metric.unit)}"
            f"<div class='note'>{before}</div></td>"
            f"<td class='num'>{_metric_value(item.after_mean, item.metric.unit)}"
            f"<div class='note'>{after}</div></td>"
            f"<td class='num'>{change}</td>"
            f"<td><span class='status {css}'>{icon} {word}</span></td></tr>"
        )
    advice = ""
    if comparison.repeat_advice:
        advice = ("<p class='note'>للحكم على الفرق التقط كل حالة ثلاث مرات على الأقل في نفس المشهد. مع تشغيل واحد لا "
                  "يُعرف مقدار الاختلاف الطبيعي بين الالتقاطات، فيظهر الاتجاه فقط.</p>")
    rule = ("<p class='note'>«أفضل» يعني أن كل التقاط بعد التغيير أفضل من كل التقاط قبله، والفرق في المتوسط 2% أو "
            "أكثر. غير ذلك «غير واضح».</p>")
    return (
        "<div class='card'><div class='scroll'><table><thead><tr><th>المقياس</th><th class='num'>قبل</th><th class='num'>بعد</th>"
        "<th class='num'>التغيير</th><th>الحكم</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        + rule + advice + "</div>"
    )


def render_runs(model: ReportModel) -> str:
    """One row per capture, so every run given on the command line is visible."""
    rows = []
    sides = [("قبل", r) for r in model.before] + [("بعد" if model.before else "", r) for r in model.runs]
    for side, run in sides:
        stats = run.stats
        rows.append(
            f"<tr><td>{side}</td><td>{_text(run.label)}<div class='note'>{_text(run.process_name)}</div></td>"
            f"<td class='num'>{stats.duration_s:.1f} s</td><td class='num'>{_num(stats.avg_fps)}</td>"
            f"<td class='num'>{_num(stats.low_1pct_fps)}</td><td class='num'>{_num(stats.low_01pct_fps)}</td>"
            f"<td class='num'>{_num(stats.percentiles_ms.get(99.0, stats.max_frame_time_ms), 2)}</td>"
            f"<td class='num'>{run.spikes}</td></tr>"
        )
    return (
        "<div class='card'><div class='scroll'><table><thead><tr><th></th><th>الالتقاط</th><th class='num'>المدة</th>"
        "<th class='num'>متوسط FPS</th><th class='num'>أدنى 1%</th><th class='num'>أدنى 0.1%</th>"
        "<th class='num'>p99 ms</th><th class='num'>القفزات</th></tr></thead><tbody>" + "".join(rows)
        + "</tbody></table></div><p class='note'>المخطط والأحداث أدناه للالتقاط الأول"
        + (" بعد التغيير" if model.before else "") + "؛ أرقام كل التقاط في هذا الجدول.</p></div>"
    )


def render_events(run: ReportRun) -> str:
    if not run.events:
        return "<p class='note'>لا قفزات ولا هبوط يحتاج تفسيراً في هذا الالتقاط.</p>"
    rows = []
    for event in run.events[:MAX_EVENTS]:
        rows.append(
            f"<tr><td class='num'>{event.start_s:.2f} s</td><td>{KIND_AR.get(event.kind, escape(event.kind))}</td>"
            f"<td class='num'>{event.peak_ms:.2f} ms</td><td><b>{_text(event.title_ar)}</b>"
            f"<div class='note'>{_text(event.confidence_ar)}</div></td>"
            # The explanation can name a background process taken from the capture.
            f"<td>{_text(event.explanation_ar)}<div class='note'>{_text(event.fix_ar)}</div></td></tr>"
        )
    more = ""
    if len(run.events) > MAX_EVENTS:
        more = f"<p class='note'>و {len(run.events) - MAX_EVENTS} حدثاً آخر في summary.json.</p>"
    return (
        "<div class='card'><div class='scroll'><table><thead><tr><th class='num'>الوقت</th><th>النوع</th><th class='num'>أطول إطار</th>"
        "<th>السبب الأرجح</th><th>الشرح والحل</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        + more + "</div>"
    )


def _seconds_table(run: ReportRun, label: str) -> str:
    rows = "".join(
        f"<tr><td class='num'>{second}</td><td class='num'>{frames}</td><td class='num'>{fps:.1f}</td>"
        f"<td class='num'>{slowest:.2f}</td></tr>"
        for second, frames, fps, slowest in run.seconds
    )
    return (
        f"<details><summary>جدول البيانات: {_text(label)}</summary><div class='scroll'><table><thead><tr><th class='num'>الثانية</th>"
        "<th class='num'>الإطارات</th><th class='num'>متوسط FPS</th><th class='num'>أطول إطار ms</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div></details>"
    )


def _script_json(data: object) -> str:
    """JSON that cannot end the script element or break out of it."""
    text = json.dumps(data, ensure_ascii=True, allow_nan=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_report_html(model: ReportModel, generated_at: datetime, title: str = "") -> str:
    main = model.runs[0]
    chart, data = render_chart(model)
    series = _chart_series(model)
    legend = ""
    if len(series) > 1:
        legend = "<div class='legend'>" + "".join(
            f"<span><span class='key' style='background:{color}'></span>{_text(label)}</span>"
            for label, color, _ in series
        ) + "</div>"
    heading = _text(title or main.process_name)
    sections = [
        f"<h1>تقرير FrameDoctor: {heading}</h1>",
        f"<p class='sub'>{len(model.runs) + len(model.before)} التقاط · أُنشئ {escape(generated_at.strftime('%Y-%m-%d %H:%M'))}</p>",
    ]
    for warning in model.warnings:
        sections.append(f"<p class='warn note'>{escape(warning)}</p>")
    if model.comparison is not None:
        sections += ["<h2>قبل وبعد</h2>", render_comparison(model.comparison)]
    if len(model.runs) + len(model.before) > 1:
        sections += ["<h2>كل الالتقاطات</h2>", render_runs(model)]
    sections += [
        f"<h2>{'بعد التغيير' if model.before else 'الالتقاط'}: {_text(main.label)}</h2>",
        _tiles(main),
        "<h2>زمن الإطار عبر الالتقاط</h2>",
        f"<div class='card'>{legend}<div class='chart'>{chart}<div class='tip' id='fd-tip'></div></div>"
        "<p class='note'>كل نقطة زمن إطار؛ الدوائر عند القفزات. يُعرض أبطأ وأسرع إطار في كل شريحة زمنية فلا تختفي "
        "أي قفزة. مرّر المؤشر أو استخدم الأسهم لقراءة القيم.</p>"
        + "".join(_seconds_table(run, label) for label, _, run in series) + "</div>",
        "<h2>القفزات والهبوط وأسبابها</h2>",
        render_events(main),
    ]
    if main.notes:
        sections.append("<h2>ملاحظات القراءة</h2><ul class='notes'>"
                        + "".join(f"<li>{_text(note)}</li>" for note in main.notes) + "</ul>")
    sections.append(f"<p class='note'>FrameDoctor {escape(__version__)} · ملف محلي، لا يتصل بأي خادم.</p>")
    return (
        "<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>تقرير FrameDoctor</title><style>{CSS}</style></head><body><main class='fd'>"
        + "".join(sections)
        + f"</main><script type='application/json' id='fd-data'>{_script_json(data)}</script>"
        f"<script>{SCRIPT}</script></body></html>\n"
    )
