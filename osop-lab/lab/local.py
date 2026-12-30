"""Public single-run CLI, packaged independently of the Flask application."""
import argparse
import html
import sys
from datetime import datetime
from tempfile import TemporaryDirectory

from . import ROOT, RUN_CONFIG
from .evaluation import assess, write_report
from .runner import BuildError, compile_project


def chart(label, samples, span, events=()):
    pairs = [(x, y) for x, y in samples if y is not None]
    if not pairs:
        return ""
    maximum = max(y for _, y in pairs)
    scale = maximum or 1
    points = " ".join(f"{x*840/span:.1f},{140-y*138/scale:.1f}" for x, y in pairs)
    markers = []
    for t, y, event in events:
        x, v = t * 840 / span, 140 - y * 138 / scale
        if event == "timeout":
            markers.append(f'<path fill="#bf2347" d="M{x:.1f} {v-4:.1f}l4 7h-8Z"/>')
        elif event == "retry":
            markers.append(f'<path fill="#c35b06" d="M{x:.1f} {v-3:.1f}l3 3 -3 3 -3 -3Z"/>')
    return (f"<h3>{label}　峰值 {maximum:.3f}</h3>"
            '<svg role="img" viewBox="-4 -5 850 150"><path d="M0 0V140H844" fill="none" stroke="#899caa"/>'
            f'<polyline points="{points}" fill="none" stroke="#09766e" stroke-width="2"/>{"".join(markers)}</svg>'
            f'<div>0 s <span style="float:right">{span} s</span></div>')


def save(case, folder, report, logs):
    folder.mkdir(parents=True)
    write_report(folder / "report.json", report)
    (folder / "debug.log").write_text("\n".join(logs), encoding="utf-8")
    row = report["rounds"][0]
    metrics = row.get("metrics", {})
    score = "不计分" if case == "basic" else f'参考分 {row["final_score"]} / {row["max_score"]}'
    status = "正确性检查通过" if row["valid"] else html.escape(row.get("reason") or "检查失败")
    title = RUN_CONFIG[case]["label"] + " · " + score
    page = ['<!doctype html><html lang="zh"><meta charset="utf-8"><title>OSOP 公开实验</title>',
            '<style>body{margin:32px auto;padding:0 20px;max-width:850px;font:16px/1.7 sans-serif;color:#18364d}'
            'h3{margin-bottom:4px}td{padding:3px 20px 3px 0}svg{width:100%;background:#f1f7fa}</style>',
            f"<p>OSOP　/　公开单轮实验</p><h1>{title}</h1><p>{status}</p><table>"]
    for key, name in [("first_sent", "首发"), ("delivered", "交付"), ("goodput_mbps", "有效吞吐 Mbit/s"),
                      ("queueing_delay_p95_ms", "排队 P95 ms"), ("first_lost", "首发丢失"),
                      ("retransmissions", "重传"), ("timeout_events", "超时事件"),
                      ("duplicate_delivery_count", "重复交付"), ("out_of_order_count", "交付序号回退")]:
        value = metrics.get(key)
        field = "—" if value is None else f"{value:.4f}" if isinstance(value, float) else str(value)
        page.append(f"<tr><td>{name}</td><td>{field}</td></tr>")
    page.append("</table>")
    seconds = RUN_CONFIG[case]["duration_s"]
    for key, name in [("goodput_by_second", "每秒有效吞吐 Mbit/s"),
                      ("queueing_delay_p95_by_second", "每秒排队 P95 ms"),
                      ("first_lost_by_second", "每秒首发丢失（包）"), ("reorder_p95_by_second", "乱序等待 P95 ms")]:
        page.append(chart(name, ((i + .5, v) for i, v in enumerate(metrics.get(key, []))), seconds))
    samples = metrics.get("sender_samples", [])
    if samples:
        page.append("<h2>发送端采样</h2><p>窗口和 RTO 曲线中的橙色菱形标出重传，红色三角形标出超时。"
                    "图中仅显示主测样本。可在 report.json 中按报文序号对照两端事件。</p>")
        paths = RUN_CONFIG[case]["paths"]
        for path in range(paths):
            prefix = ("路径 A · " if not path else "路径 B · ") if paths == 2 else ""
            for key, name in [("cwnd", "拥塞窗口（包）"), ("flight", "在途报文（包）"),
                              ("rtt", "平滑 RTT（ms）"), ("rto", "RTO（ms）")]:
                values = [(s["ms"]/1000, (s if s.get("path", 0) == path else s["other"])[key])
                          for s in samples]
                events = [(s["ms"]/1000, s[key], s["event"]) for s in samples
                          if s.get("path", 0) == path and key in ("cwnd", "rto") and s["event"] in ("retry", "timeout")]
                page.append(chart(prefix + name, values, seconds, events))
    if metrics.get("receiver_samples"):
        page.append("<h2>接收端采样</h2><p>时间从接收端首次处理报文起算。两条路径共用同一个乱序缓存。</p>")
        page.append(chart("乱序缓存（包）", ((s["ms"]/1000, s["cache"]) for s in metrics["receiver_samples"]), seconds))
    page.append('<p><a href="report.json">详细数据</a>　<a href="debug.log">调试日志</a></p></html>')
    (folder / "report.html").write_text("".join(page), encoding="utf-8")
    print(title, status, folder / "report.html", flush=True)
    return row["valid"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=[*RUN_CONFIG, "all"])
    args = parser.parse_args()
    dest = ROOT / "results" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    ok = True
    with TemporaryDirectory(prefix="osop-") as tmp:
        try:
            build_log = compile_project(tmp, template=ROOT)
        except BuildError as exc:
            raise SystemExit(str(exc)) from None
        if build_log:
            print(build_log, file=sys.stderr, flush=True)
        for case in (["basic", "weak", "mobile", "datacenter", "satellite"] if args.case == "all" else [args.case]):
            print("正在运行", RUN_CONFIG[case]["label"], flush=True)
            logs = [build_log] if build_log else []
            report = assess(tmp, case, mode="practice" if case == "basic" else "debug",
                            debug=lambda index, message: logs.append(message), notice=print)
            ok &= save(case, dest / case, report, logs)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
