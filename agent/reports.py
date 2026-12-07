"""Statistics Aggregation & Report Exporters (CSV for Excel & Printable HTML/PDF)."""
from __future__ import annotations

import csv
import html
import io
import time
from typing import Any

from .database import Database


def build_stats_summary(
    db: Database, hardware_profile: dict[str, Any], focus_state: dict[str, Any]
) -> dict[str, Any]:
    history = db.get_telemetry_history(500)
    alerts = db.get_alerts(200)
    logs = db.get_command_logs(200)

    def _agg(key: str) -> dict[str, float | None]:
        vals = [float(r[key]) for r in history if r.get(key) is not None]
        if not vals:
            return {"avg": None, "max": None, "min": None}
        return {
            "avg": round(sum(vals) / len(vals), 1),
            "max": round(max(vals), 1),
            "min": round(min(vals), 1),
        }

    sev_counts = {"info": 0, "warning": 0, "critical": 0}
    for a in alerts:
        s = a.get("severity", "info")
        sev_counts[s] = sev_counts.get(s, 0) + 1

    cmd_counts: dict[str, int] = {}
    for l in logs:
        c = l.get("command", "other")
        cmd_counts[c] = cmd_counts.get(c, 0) + 1
    top_commands = sorted(
        [{"command": k, "count": v} for k, v in cmd_counts.items()],
        key=lambda x: x["count"],
        reverse=True,
    )[:8]

    return {
        "generated_at": time.time(),
        "samples": len(history),
        "cpu": _agg("cpu_percent"),
        "ram": _agg("ram_percent"),
        "gpu_temp": _agg("gpu_temp"),
        "gpu_util": _agg("gpu_util"),
        "battery": _agg("battery_percent"),
        "net_down": _agg("net_down_kbps"),
        "alerts_total": len(alerts),
        "alerts_by_severity": sev_counts,
        "commands_total": len(logs),
        "top_commands": top_commands,
        "pomodoro_completed": focus_state.get("completed_sessions", 0),
        "hardware": {
            "model": f"{hardware_profile.get('manufacturer', '')} {hardware_profile.get('model', '')}".strip(),
            "cpu": (hardware_profile.get("cpu") or {}).get("name", ""),
            "gpu": (hardware_profile.get("gpu") or {}).get("name", ""),
            "ram_gb": hardware_profile.get("ram_total_gb"),
        },
    }


def export_telemetry_csv(db: Database, limit: int = 500) -> str:
    rows = db.get_telemetry_history(limit)
    out = io.StringIO()
    # UTF-8 BOM so Vietnamese headers open cleanly in Microsoft Excel
    out.write("\ufeff")
    writer = csv.writer(out)
    writer.writerow(
        [
            "Thời gian",
            "CPU (%)",
            "RAM (%)",
            "Nhiệt độ GPU (°C)",
            "Tải GPU (%)",
            "Pin (%)",
            "Mạng Tải xuống (KB/s)",
            "Mạng Tải lên (KB/s)",
        ]
    )
    for r in rows:
        t_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"]))
        writer.writerow(
            [
                t_str,
                r.get("cpu_percent"),
                r.get("ram_percent"),
                r.get("gpu_temp"),
                r.get("gpu_util"),
                r.get("battery_percent"),
                r.get("net_down_kbps"),
                r.get("net_up_kbps"),
            ]
        )
    return out.getvalue()


def export_report_html(
    db: Database, hardware_profile: dict[str, Any], focus_state: dict[str, Any]
) -> str:
    s = build_stats_summary(db, hardware_profile, focus_state)
    alerts = db.get_alerts(15)
    now_str = time.strftime("%d/%m/%Y %H:%M:%S")

    def _fmt(v: Any, unit: str = "") -> str:
        return "--" if v is None else f"{v}{unit}"

    alert_rows = "".join(
        f"<tr><td>{time.strftime('%H:%M:%S', time.localtime(a['ts']))}</td>"
        f"<td>{html.escape(a['severity'].upper())}</td>"
        f"<td>{html.escape(a['title'])}</td>"
        f"<td>{html.escape(a['message'])}</td></tr>"
        for a in alerts
    ) or "<tr><td colspan='4'>Chưa có cảnh báo nào</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8" />
<title>Báo cáo hệ thống NexDesk IoT — {now_str}</title>
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 28px auto; max-width: 900px; line-height: 1.5; }}
  .head {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 2px solid #0284c7; padding-bottom: 12px; margin-bottom: 20px; }}
  h1 {{ margin: 0; font-size: 22px; color: #0284c7; }}
  .meta {{ font-size: 13px; color: #475569; }}
  .grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 16px 0; }}
  .box {{ border: 1px solid #cbd5e1; border-radius: 10px; padding: 12px; background: #f8fafc; }}
  .box small {{ color: #64748b; display: block; }}
  .box strong {{ font-size: 20px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }}
  th {{ background: #e2e8f0; }}
  .print-btn {{ padding: 8px 16px; background: #0284c7; color: #fff; border: none; border-radius: 8px; cursor: pointer; font-weight: 600; }}
  @media print {{ .print-btn {{ display: none; }} }}
</style>
</head>
<body>
  <div class="head">
    <div>
      <h1>BÁO CÁO GIÁM SÁT HỆ THỐNG NEXDESK IoT</h1>
      <div class="meta">Thời điểm xuất: {now_str} · Mẫu dữ liệu: {s['samples']} bản ghi SQLite</div>
    </div>
    <button class="print-btn" onclick="window.print()">🖨️ In / Lưu PDF</button>
  </div>

  <h3>1. Cấu hình thiết bị</h3>
  <table>
    <tr><th>Thiết bị</th><td>{html.escape(s['hardware']['model'])}</td><th>Tổng RAM</th><td>{_fmt(s['hardware']['ram_gb'], ' GB')}</td></tr>
    <tr><th>CPU</th><td>{html.escape(s['hardware']['cpu'])}</td><th>GPU</th><td>{html.escape(s['hardware']['gpu'])}</td></tr>
  </table>

  <h3>2. Tổng hợp hiệu năng</h3>
  <div class="grid">
    <div class="box"><small>CPU Trung bình / Đỉnh</small><strong>{_fmt(s['cpu']['avg'], '%')} / {_fmt(s['cpu']['max'], '%')}</strong></div>
    <div class="box"><small>RAM Trung bình / Đỉnh</small><strong>{_fmt(s['ram']['avg'], '%')} / {_fmt(s['ram']['max'], '%')}</strong></div>
    <div class="box"><small>GPU Temp TB / Đỉnh</small><strong>{_fmt(s['gpu_temp']['avg'], '°C')} / {_fmt(s['gpu_temp']['max'], '°C')}</strong></div>
    <div class="box"><small>Phiên Pomodoro hoàn thành</small><strong>{s['pomodoro_completed']} phiên</strong></div>
  </div>

  <h3>3. Cảnh báo gần nhất ({s['alerts_total']} tổng cộng)</h3>
  <table>
    <thead><tr><th>Thời gian</th><th>Mức độ</th><th>Tiêu đề</th><th>Nội dung</th></tr></thead>
    <tbody>{alert_rows}</tbody>
  </table>
</body>
</html>"""
