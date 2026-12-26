"""离线渲染控制台体检报告。只接收数据，不读取或写入文件。"""
from datetime import datetime, timezone
from html import escape
import math
import re


def _text(value, limit=400):
    if not isinstance(value, str):
        return "—"
    value = "".join(c for c in value if c.isprintable())[:limit]
    # 隐去常见凭据、路径、链接和长标识符。
    value = re.sub(r'(?i)(?:https?://|codex://|file://)\S+|\b(?:sk-|bearer\s+)\S+|'
                   r'[A-Za-z]:[\\/]\S+|\\\\\S+|(?<!\w)/(?:[\w.-]+/)+\S*|'
                   r'\b[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\b|\b[\da-f]{32,}\b',
                   "[已隐藏]", value)
    return escape(value or "—", quote=True)


def _time(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%m-%d %H:%M UTC")


def _pct(n, d):
    return f"{100*n/d:.2f}%" if d else "—"


def _quantile(values, q):
    if not values:
        return None
    a = sorted(values)
    return a[max(0, math.ceil(q * len(a)) - 1)]


def _num(value):
    return type(value) is int and 0 <= value < 2**63


def _value(v):
    return f"{v/1000:,.1f} ms" if v is not None else "—"


def _episodes(slots, start):
    """缺样本切断异常链，只有紧邻成功样本才确认恢复。"""
    out = []
    begin = None
    for i in range(2881):
        row = slots.get(i)
        bad = row is not None and not row["ok"]
        if bad and begin is None:
            begin = i
        if not bad and begin is not None:
            restored = row is not None and row["ok"]
            out.append((begin, i-1, i if restored else None))
            begin = None
    return out


def render(rows, notes, summary):
    """返回 UTF-8 HTML。48 小时窗口从首个有效样本开始。"""
    usable = []
    invalid = 0
    for row in rows:
        try:
            wall = row["wall"]
            if (type(wall) not in (int, float) or not math.isfinite(wall)
                    or not 0 <= wall < 253402128000 or not _num(row["n"])
                    or type(row["ok"]) is not bool or not _num(row["latency_us"])):
                raise ValueError()
            usable.append(row)
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid += 1
    anchor = min(usable, key=lambda r: r["n"]) if usable else None
    start = (anchor["wall"] - anchor["n"]*60) if anchor and anchor["n"] < 2880 else None
    if start is None or start < 0:
        start = None
        invalid += len(usable)
        usable = []
    slots = {}
    duplicates = 0
    sequence = set()
    for row in usable:
        minute = round((row["wall"]-start)/60)
        if minute >= 2880 and row["n"] >= 2880:
            continue
        if not 0 <= minute < 2880:
            invalid += 1
            continue
        if minute in slots or row["n"] in sequence:
            duplicates += 1
            continue
        slots[minute] = row
        sequence.add(row["n"])
    observed = len(slots)
    good = sum(r["ok"] for r in slots.values())
    bad = observed-good
    missing = 2880-observed
    complete = observed == 2880 and not invalid and not duplicates and sequence == set(range(2880)) and all(r["n"] == i for i,r in slots.items())
    latencies = [r["latency_us"] for r in slots.values() if r["ok"]]
    p50, p95 = _quantile(latencies, .5), _quantile(latencies, .95)
    peak = max(latencies, default=None)
    state = "完整覆盖，存在失败" if complete and bad else "完整覆盖，未见探测失败" if complete else "覆盖不足，尚不能判定通过"
    early, late = ([r["latency_us"] for i, r in slots.items() if a <= i < a+360 and r["ok"]]
                   for a in (0, 2520))
    first, last = _quantile(early, .95), _quantile(late, .95)
    if not complete or min(len(early), len(late)) < 342 or not first:
        trend = "采样不完整或有效数据不足，暂不比较。"
    else:
        trend = f"末段相对首段变化 {(last-first)/first:+.1%}。"
    esc_time = lambda i: _time(start+i*60) if start is not None else "—"
    hours = []
    points = []
    for hour in range(48):
        batch = [slots[i] for i in range(hour*60, (hour+1)*60) if i in slots]
        success = sum(r["ok"] for r in batch)
        times = [r["latency_us"] for r in batch if r["ok"]]
        readings = [r["tokens"] for r in batch if r["ok"] and _num(r.get("tokens"))]
        if times:
            points.append((hour, _quantile(times,.95)/1000))
        mean = f"{sum(readings)/len(readings):,.1f}" if readings else "—"
        hours.append(f'<tr><td>{esc_time(hour*60)}</td><td>{_pct(success,len(batch))}</td>'
                     f'<td>{success}</td><td>{len(batch)-success}</td><td>{60-len(batch)}</td>'
                     f'<td>{_value(_quantile(times,.5))}</td><td>{_value(_quantile(times,.95))}</td>'
                     f'<td>{_value(max(times, default=None))}</td><td>{mean}</td></tr>')
    # 每小时独立柱，缺测不连线。
    ymax = max(1, max((v for _, v in points), default=0))
    bars = "".join(f'<rect x="{42+i*14}" y="{150-110*v/ymax:.2f}" width="9" '
                   f'height="{110*v/ymax:.2f}" rx="2" fill="#31877f"/>' for i,v in points)
    chart = (f'<svg viewBox="0 0 740 185" role="img" aria-label="每小时 P95 探测耗时（毫秒）">'
             f'<path d="M38 40V150H720" fill="none" stroke="#a7b6c4"/>'
             f'<text x="4" y="44">{ymax:.1f}</text><text x="16" y="154">0</text>{bars}'
             f'<text x="42" y="173">0h</text><text x="365" y="173">24h</text>'
             f'<text x="685" y="173">48h</text></svg>')
    labels = dict(request="请求失败", agents="分工", owner="主控", scope="任务归属", status="状态",
                  alerts="告警", tokens="用量", transfer="接管", reading="读数", shape="结构",
                  identity="服务身份", projects="项目")
    windows = []
    for a,b,restored in _episodes(slots,start):
        issues = sorted({labels.get(key,"其他") for k in range(a,b+1) for key in slots[k].get("issues",[]) if isinstance(key,str)})
        windows.append(f'<tr><td>{esc_time(a)}</td><td>{esc_time(b)}</td><td>{b-a+1}</td>'
                       f'<td>{"、".join(issues) or "未分类"}</td><td>{esc_time(restored) if restored is not None else "未确认恢复"}</td></tr>')
    gaps = []
    i = 0
    while i < 2880:
        if i in slots:
            i += 1
            continue
        a = i
        while i < 2880 and i not in slots:
            i += 1
        gaps.append(f'<li>{esc_time(a)} 至 {esc_time(i-1)} · {i-a} 分钟</li>')
    note_html = []
    for note in notes:
        if not isinstance(note, dict):
            continue
        epoch = note.get("epoch")
        when = f"第 {epoch+1} 轮复核" if type(epoch) is int and 0<=epoch<3 else "复核记录"
        note_html.append(f'<article><small>{when}</small><h3>{_text(note.get("topic"))}</h3>'
                         f'<p>{_text(note.get("finding"))}</p><p><b>依据</b> {_text(note.get("evidence"))}</p>'
                         f'<p><b>建议</b> {_text(note.get("next"))}</p></article>')
    digest = summary.get("sha256", "") if isinstance(summary, dict) else ""
    digest = digest[:12] if isinstance(digest,str) and re.fullmatch(r"[a-fA-F0-9]{64}",digest) else "未提供有效摘要"
    cards = "".join(f'<div class="card"><small>{label}</small><strong>{value}</strong><span>{sub}</span></div>'
                    for label,value,sub in [
                        ("探测可用率",_pct(good,observed),"仅以实际采样为分母"),
                        ("采样覆盖",_pct(observed,2880),f"{observed} / 2880 分钟"),
                        ("失败采样",str(bad),f"缺采样 {missing} 分钟"),
                        ("成功请求 P95",_value(p95),f"P50 {_value(p50)} · 峰值 {_value(peak)}")])
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>控制台 48 小时可靠性体检</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f1f5f7;color:#203349;font:15px/1.65 "Microsoft YaHei","Segoe UI",sans-serif}}
main{{max-width:1120px;margin:auto;padding:28px}}header{{background:#19374a;color:white;border-radius:20px;padding:30px}}
h1,h2,h3,p{{margin:0 0 10px}}h1{{font-size:clamp(24px,4vw,40px)}}h2{{font-size:21px}}small,span{{color:#526b7e}}
header small,header p{{color:#c7dce5}}.badge{{display:inline-block;background:#d7ebe4;color:#17564c;padding:5px 12px;border-radius:20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:18px 0}}
.card,section{{background:white;border:1px solid #d9e3e9;border-radius:15px;padding:18px}}
.card strong,.card span{{display:block}}.card strong{{font-size:26px;color:#176c64}}section{{margin:14px 0}}
table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{text-align:left;padding:8px;border-bottom:1px solid #e2e9ed}}
th{{background:#f0f5f6}}.scroll{{overflow:auto}}svg{{width:100%;max-height:240px}}svg text{{font:12px sans-serif;fill:#526b7e}}
article{{border-left:3px solid #31877f;padding:10px 14px;margin:10px 0;background:#f5f8f8}}footer{{color:#526b7e;font-size:13px}}ul{{padding-left:22px}}
@media print{{body{{background:white}}main{{padding:0}}section{{break-inside:avoid}}}}
</style></head><body><main><header><small>CONTINUUM · 本机可靠性</small><h1>控制台 48 小时可靠性体检</h1>
<p>仅观测一套隔离的本机服务。三项目为固定样例，Token 值用于核对数据一致性。</p><p>计划窗口 {esc_time(0)} 至 {esc_time(2880)}</p><b class="badge">{state}</b></header>
<div class="grid">{cards}</div>
<section><h2>开头和最后 6 小时，响应有何变化？</h2>
<p>成功请求 P95 从 <b>{_value(first)}</b>（{len(early)} 次）到 <b>{_value(last)}</b>（{len(late)} 次）。{trend}</p>
<p>每段至少需要 342 次成功探测。P95 表示 95% 的成功请求在该时间内完成。机器负载也会影响耗时。</p></section>
<section><h2>每小时响应耗时</h2><p>展示每小时成功探测的 P95 耗时，单位为毫秒，包含回环请求和数据核对。空白代表没有成功样本。</p>{chart}</section>
<section><h2>连续异常与恢复</h2><div class="scroll"><table><thead><tr><th>首次失败</th><th>末次失败</th><th>连续分钟</th><th>异常类别</th><th>恢复观测</th></tr></thead><tbody>{''.join(windows) or '<tr><td colspan="5">未记录连续失败窗口</td></tr>'}</tbody></table></div>
<p>缺采样会中断异常链，恢复需要紧邻成功采样确认。</p></section>
<section><h2>缺采样窗口</h2><ul>{''.join(gaps) or '<li>无缺采样</li>'}</ul><p>无效行 {invalid}，重复分钟或序号 {duplicates}。缺口不计为成功。</p></section>
<section><h2>主控复核与诊断建议</h2>{''.join(note_html) or '<p>尚无复核结论。</p>'}
<p>建议核对失败窗口的服务日志、响应延迟及缺采样原因，修复后复测。</p></section>
<section><h2>逐小时记录</h2><p>按首个样本起的 48 小时统计。成功探测中有 {sum(v >= 100000 for v in latencies)} 次耗时达到 100 毫秒。此阈值用于排查。</p><div class="scroll"><table><thead><tr><th>小时起点</th><th>可用率</th><th>成功</th><th>失败</th><th>缺采样</th><th>P50</th><th>P95</th><th>峰值</th><th>Token 均值</th></tr></thead><tbody>{''.join(hours)}</tbody></table></div></section>
<section><h2>测试边界</h2><p>本报告仅反映隔离控制台的观察接口与合成数据。可用率按已观测分钟计算，延迟仅统计成功请求，分位数使用最近秩法。完整覆盖仍需核对链摘要、序号与时间连续性。交接和审批须独立验收，不能由本报告证明。</p></section>
<footer>末次样本链摘要前缀 · {digest} · 无外部资源</footer></main></body></html>"""
    return html.encode("utf-8")
