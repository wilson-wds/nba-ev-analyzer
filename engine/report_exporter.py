"""A4 單頁賽前客觀數據情報表 HTML 匯出引擎（零外部依賴，支援直接列印或轉存 PDF）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any

import config

TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))

_COMMON_CSS = """
@page { size: A4 portrait; margin: 10mm; }
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 16px;
  background: #f3f4f6;
  color: #111827;
  font-family: "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", -apple-system, sans-serif;
  font-size: 12px;
  line-height: 1.45;
}
.sheet {
  max-width: 210mm;
  margin: 0 auto;
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 16px 18px;
  box-shadow: 0 4px 16px rgba(0,0,0,0.08);
}
.toolbar {
  max-width: 210mm;
  margin: 0 auto 10px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.btn-print {
  background: #111827;
  color: #facc15;
  border: 1px solid #111827;
  border-radius: 6px;
  padding: 8px 16px;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}
.btn-print:hover { background: #1f2937; }
.header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  border-bottom: 3px solid #111827;
  padding-bottom: 8px;
  margin-bottom: 10px;
}
.header-title { font-size: 18px; font-weight: 800; color: #111827; }
.header-sub { font-size: 11px; color: #4b5563; margin-top: 2px; }
.header-badge {
  background: #facc15;
  color: #111827;
  font-weight: 800;
  font-size: 11px;
  padding: 3px 9px;
  border-radius: 4px;
  white-space: nowrap;
}
.matchup-bar {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  background: #111827;
  color: #ffffff;
  border-radius: 6px;
  padding: 10px 14px;
  margin-bottom: 10px;
}
.team-col { display: flex; flex-direction: column; }
.team-col.right { text-align: right; }
.team-name { font-size: 16px; font-weight: 800; color: #facc15; }
.team-meta { font-size: 11px; color: #d1d5db; margin-top: 2px; }
.vs-box { text-align: center; padding: 0 12px; }
.vs-score { font-size: 20px; font-weight: 800; color: #ffffff; }
.vs-status { font-size: 10px; color: #facc15; }
.tags-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 10px;
}
.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 10.5px;
  font-weight: 700;
  border: 1px solid #111827;
  background: #ffffff;
  color: #111827;
}
.tag.warn { background: #facc15; color: #111827; border-color: #ca8a04; }
.tag.dark { background: #111827; color: #facc15; border-color: #111827; }
.section-title {
  font-size: 12.5px;
  font-weight: 800;
  color: #111827;
  border-left: 4px solid #facc15;
  padding-left: 7px;
  margin: 10px 0 6px;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
  margin-bottom: 8px;
}
th, td {
  border: 1px solid #d1d5db;
  padding: 4px 6px;
  text-align: center;
}
th {
  background: #f3f4f6;
  color: #111827;
  font-weight: 700;
}
td.left, th.left { text-align: left; }
.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.box {
  border: 1px solid #d1d5db;
  border-radius: 5px;
  padding: 8px 10px;
  background: #fafafa;
}
.box h4 {
  margin: 0 0 5px;
  font-size: 11.5px;
  font-weight: 800;
  color: #111827;
  border-bottom: 1px solid #e5e7eb;
  padding-bottom: 3px;
}
.muted { color: #6b7280; }
.footer {
  margin-top: 10px;
  padding-top: 6px;
  border-top: 1px dashed #9ca3af;
  font-size: 10px;
  color: #4b5563;
  display: flex;
  justify-content: space-between;
  gap: 10px;
}
@media print {
  body { background: #ffffff; padding: 0; }
  .no-print { display: none !important; }
  .sheet {
    max-width: none;
    border: none;
    border-radius: 0;
    box-shadow: none;
    padding: 0;
  }
  .matchup-bar, .header-badge, .tag.warn, .tag.dark, th {
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
}
"""


def _fmt(val: Any, suffix: str = "", signed: bool = False, decimals: int = 1, fallback: str = "待串接") -> str:
    if isinstance(val, (int, float)):
        fmt_str = f"{val:+.{decimals}f}" if signed else f"{val:.{decimals}f}"
        return f"{fmt_str}{suffix}"
    return fallback


def _build_fatigue_tags_html(game: dict[str, Any]) -> str:
    raw = game.get("raw") or {}
    h_s = escape(str(raw.get("home_short") or game.get("home_team") or "主隊"))
    a_s = escape(str(raw.get("away_short") or game.get("away_team") or "客隊"))
    tags: list[str] = []

    if game.get("away_b2b"):
        tags.append(f'<span class="tag dark">{a_s} B2B 背靠背</span>')
    if game.get("home_b2b"):
        tags.append(f'<span class="tag dark">{h_s} B2B 背靠背</span>')
    if raw.get("away_3in4"):
        tags.append(f'<span class="tag warn">{a_s} 4天3戰</span>')
    if raw.get("home_3in4"):
        tags.append(f'<span class="tag warn">{h_s} 4天3戰</span>')

    a_7d = raw.get("away_games_7d")
    h_7d = raw.get("home_games_7d")
    if a_7d is not None or h_7d is not None:
        tags.append(f'<span class="tag">近7天賽程：{a_s} {a_7d if a_7d is not None else "-"} 場 / {h_s} {h_7d if h_7d is not None else "-"} 場</span>')

    a_r = raw.get("away_rest_days")
    h_r = raw.get("home_rest_days")
    if a_r is not None or h_r is not None:
        tags.append(f'<span class="tag">休息天數：{a_s} {a_r if a_r is not None else "-"} 天 / {h_s} {h_r if h_r is not None else "-"} 天</span>')

    if str(game.get("home_abbr", "")).upper() in config.HIGH_ALTITUDE_TEAM_ABBRS:
        tags.append('<span class="tag warn">丹佛高海拔主場</span>')

    open_sp = raw.get("open_spread")
    cur_sp = game.get("ref_spread")
    if open_sp is not None and cur_sp is not None:
        move = f"{open_sp:+.1f} → {cur_sp:+.1f}" if open_sp != cur_sp else f"{cur_sp:+.1f}（未異動）"
        tags.append(f'<span class="tag">主讓盤口變化：{move}</span>')
    if game.get("ref_over_under") is not None:
        tags.append(f'<span class="tag">大小分基準線：{game["ref_over_under"]:.1f}</span>')

    return "".join(tags) if tags else '<span class="tag">無特殊賽程疲勞標記</span>'


def _format_trend_summary(trend: dict[str, Any] | None, label: str) -> str:
    if not trend or not trend.get("sample_size"):
        return f"<strong>{escape(label)}</strong>：<span class='muted'>本機尚無歷史完賽快照累積（每日更新後將自動統計）</span>"
    n = trend["sample_size"]
    ats_txt = f"{trend['ats_wins']}過-{trend['ats_losses']}未" + (f"-{trend['ats_pushes']}走" if trend.get("ats_pushes") else "")
    ou_txt = f"{trend['ou_overs']}大-{trend['ou_unders']}小" + (f"-{trend['ou_pushes']}走" if trend.get("ou_pushes") else "")
    recent_line = "、".join(
        f"{'主' if g['is_home'] else '客'}對{escape(str(g['opp']))} {g['pts_for']}:{g['pts_against']}({g['ou'] or '-'})"
        for g in (trend.get("recent_games") or [])[:5]
    )
    return (
        f"<strong>{escape(label)}</strong>（近 {n} 場本機快照）："
        f"場均得 {trend['avg_pts_for']} / 失 {trend['avg_pts_against']} / 總分 {trend['avg_total']} ｜ "
        f"歷史讓分過盤 <b>{ats_txt}</b> ｜ 大小分 <b>{ou_txt}</b>"
        + (f"<br><span class='muted'>近期分布：{recent_line}</span>" if recent_line else "")
    )


def build_single_game_a4_html(
    game: dict[str, Any],
    *,
    detail: dict[str, Any] | None = None,
    prediction: dict[str, Any] | None = None,
    home_trends: dict[str, Any] | None = None,
    away_trends: dict[str, Any] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
) -> str:
    """產出單場賽事 A4 單頁客觀數據情報表 HTML。"""
    now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M (台灣時間)")
    raw = game.get("raw") or {}
    detail = detail or {}
    intel = detail.get("intel") or {}
    h_in = intel.get("home") or {}
    a_in = intel.get("away") or {}

    away_zh = escape(str(game.get("away_team") or "客隊"))
    home_zh = escape(str(game.get("home_team") or "主隊"))
    away_s = escape(str(raw.get("away_short") or away_zh))
    home_s = escape(str(raw.get("home_short") or home_zh))
    start_tw = escape(str(game.get("start_time_tw") or "--"))
    status_zh = escape(str(game.get("status") or "尚未開賽"))
    league_name = escape(str(game.get("league_name") or "NBA"))

    state = str(raw.get("game_state", "pre"))
    score_txt = (
        f"{raw.get('away_score')} : {raw.get('home_score')}"
        if state in ("in", "post") and raw.get("away_score") is not None and raw.get("home_score") is not None
        else "VS"
    )

    # 球隊 vs 球隊 數據情報對比列
    h_ortg_est = h_in.get("ortg_est")
    a_ortg_est = a_in.get("ortg_est")
    h_drtg_est = round((raw["home_opp_ppg"] / h_in["pace_est"]) * 100.0, 1) if (raw.get("home_opp_ppg") and h_in.get("pace_est")) else None
    a_drtg_est = round((raw["away_opp_ppg"] / a_in["pace_est"]) * 100.0, 1) if (raw.get("away_opp_ppg") and a_in.get("pace_est")) else None
    h_net_rtg = round(h_ortg_est - h_drtg_est, 1) if (h_ortg_est is not None and h_drtg_est is not None) else None
    a_net_rtg = round(a_ortg_est - a_drtg_est, 1) if (a_ortg_est is not None and a_drtg_est is not None) else None

    comp_rows = [
        ("總戰績 / 主客戰績", f"{escape(str(game.get('away_record') or '-'))}（客 {escape(str(game.get('away_away_record') or '-'))}）", f"{escape(str(game.get('home_record') or '-'))}（主 {escape(str(game.get('home_home_record') or '-'))}）"),
        ("整季場均得分 / 失分", f"{_fmt(raw.get('away_ppg'))} / {_fmt(raw.get('away_opp_ppg'))}", f"{_fmt(raw.get('home_ppg'))} / {_fmt(raw.get('home_opp_ppg'))}"),
        ("整季淨勝分 (DIFF)", _fmt(raw.get("away_point_diff"), signed=True), _fmt(raw.get("home_point_diff"), signed=True)),
        ("近 10 場戰績 / 得失分", f"{escape(str(game.get('away_last10') or '-'))} ｜ {_fmt(a_in.get('l10_ppg'))} / {_fmt(a_in.get('l10_opp_ppg'))}", f"{escape(str(game.get('home_last10') or '-'))} ｜ {_fmt(h_in.get('l10_ppg'))} / {_fmt(h_in.get('l10_opp_ppg'))}"),
        ("近 5 場平均得失分 / 總分", f"{_fmt(a_in.get('l5_ppg'))} / {_fmt(a_in.get('l5_opp_ppg'))}（總 {_fmt(a_in.get('l5_total'))}）", f"{_fmt(h_in.get('l5_ppg'))} / {_fmt(h_in.get('l5_opp_ppg'))}（總 {_fmt(h_in.get('l5_total'))}）"),
        ("估算節奏 (Pace) / 淨效率", f"Pace {_fmt(a_in.get('pace_est'))} ｜ Net {_fmt(a_net_rtg, signed=True)}", f"Pace {_fmt(h_in.get('pace_est'))} ｜ Net {_fmt(h_net_rtg, signed=True)}"),
        ("估算攻防效率 (ORtg / DRtg)", f"{_fmt(a_ortg_est)} / {_fmt(a_drtg_est)}", f"{_fmt(h_ortg_est)} / {_fmt(h_drtg_est)}"),
        ("四要素：有效命中率 (eFG%)", _fmt(a_in.get("efg_pct"), "%"), _fmt(h_in.get("efg_pct"), "%")),
        ("四要素：失誤率 (TOV%)", _fmt(a_in.get("tov_pct"), "%"), _fmt(h_in.get("tov_pct"), "%")),
        ("四要素：進攻籃板率 (ORB%)", _fmt(a_in.get("orb_pct"), "%"), _fmt(h_in.get("orb_pct"), "%")),
        ("四要素：罰球率 (FTr)", _fmt(a_in.get("ftr"), "%"), _fmt(h_in.get("ftr"), "%")),
        ("傳統命中率 (FG% / 3P% / FT%)", f"{_fmt(a_in.get('fg_pct'), '%')} / {_fmt(a_in.get('three_pct'), '%')} / {_fmt(a_in.get('ft_pct'), '%')}", f"{_fmt(h_in.get('fg_pct'), '%')} / {_fmt(h_in.get('three_pct'), '%')} / {_fmt(h_in.get('ft_pct'), '%')}"),
    ]
    comp_rows_html = "".join(
        f"<tr><td class='left'><b>{label}</b></td><td>{av}</td><td>{hv}</td></tr>"
        for label, av, hv in comp_rows
    )

    # 傷兵清單左右分組
    injuries = game.get("injuries") or []
    away_inj = [i for i in injuries if str(i.get("side", "")).lower() == "away"]
    home_inj = [i for i in injuries if str(i.get("side", "")).lower() == "home"]

    def _inj_list_html(items: list[dict[str, Any]]) -> str:
        if not items:
            return "<span class='muted'>目前無公開傷病回報</span>"
        return "<br>".join(
            f"• <b>{escape(str(x.get('player', '')))}</b> ({escape(str(x.get('position', '-')))}): {escape(str(x.get('status', '')))}"
            for x in items[:8]
        )

    # 多莊家盤口與本機快照
    books = raw.get("bookmakers") or []
    if books:
        bm_rows_html = "".join(
            f"<tr><td class='left'>{escape(str(b.get('bookmaker', '')))}</td>"
            f"<td>{_fmt(b.get('home_spread'), signed=True, fallback='--')}</td>"
            f"<td>{_fmt(b.get('home_spread_odds'), decimals=2, fallback='--')} / {_fmt(b.get('away_spread_odds'), decimals=2, fallback='--')}</td>"
            f"<td>{_fmt(b.get('over_under'), fallback='--')}</td>"
            f"<td>{_fmt(b.get('over_odds'), decimals=2, fallback='--')} / {_fmt(b.get('under_odds'), decimals=2, fallback='--')}</td></tr>"
            for b in books[:5]
        )
    else:
        bm_rows_html = "<tr><td colspan='5' class='muted'>目前尚無公開盤口資料</td></tr>"

    snap_html = ""
    if snapshots:
        snap_items = " ｜ ".join(
            f"{escape(str(s.get('captured_at', ''))[5:16])} {escape(str(s.get('bookmaker', '')))} 讓{_fmt(s.get('home_spread'), signed=True, fallback='--')} / 總{_fmt(s.get('over_under'), fallback='--')}"
            for s in snapshots[-4:]
        )
        snap_html = f"<div style='margin-top:4px;font-size:10.5px;'><b>本機盤口快照軌跡：</b>{snap_items}</div>"

    # 模型統計參考區塊（純客觀數據指標語氣）
    model_html = ""
    if prediction:
        model_html = (
            f"<div class='box' style='margin-top:8px;'>"
            f"<h4>模型客觀統計指標摘要（僅供賽事研究參考）</h4>"
            f"模型估算分差（主-客）：<b>{_fmt(prediction.get('predicted_margin'), ' 分', signed=True, decimals=2)}</b> ｜ "
            f"模型基準盤：<b>{home_s} {_fmt(prediction.get('predicted_spread'), signed=True)}</b> ｜ "
            f"盤口偏差值 (Edge)：<b>{_fmt(prediction.get('edge'), ' 分', signed=True, decimals=2)}</b> ｜ "
            f"估算總分：<b>{_fmt(prediction.get('predicted_total'), ' 分')}</b>"
            + (f" ｜ 本季交手：{escape(str(detail.get('season_series')))}" if detail.get("season_series") else "")
            + (f" ｜ ESPN BPI 主勝率：{detail['bpi_home_win_prob']:.1f}%" if detail.get("bpi_home_win_prob") is not None else "")
            + "</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <title>{league_name} 賽前客觀情報表 — {away_s} @ {home_s}</title>
  <style>{_COMMON_CSS}</style>
</head>
<body>
  <div class="toolbar no-print">
    <span style="font-weight:700;color:#374151;">📄 A4 單頁賽前客觀數據情報表預覽</span>
    <button class="btn-print" onclick="window.print()">🖨️ 列印 / 另存 A4 PDF</button>
  </div>
  <div class="sheet">
    <div class="header">
      <div>
        <div class="header-title">{league_name} 賽前客觀數據情報簡報</div>
        <div class="header-sub">開賽時間：{start_tw} ｜ 報表產生：{now_tw}</div>
      </div>
      <div class="header-badge">客觀數據情報・僅供賽事研究</div>
    </div>

    <div class="matchup-bar">
      <div class="team-col">
        <div class="team-name">客隊：{away_zh}</div>
        <div class="team-meta">總戰績 {escape(str(game.get('away_record') or '-'))} ｜ 客場 {escape(str(game.get('away_away_record') or '-'))} ｜ 近10場 {escape(str(game.get('away_last10') or '-'))}</div>
      </div>
      <div class="vs-box">
        <div class="vs-score">{score_txt}</div>
        <div class="vs-status">{status_zh}</div>
      </div>
      <div class="team-col right">
        <div class="team-name">主隊：{home_zh}</div>
        <div class="team-meta">總戰績 {escape(str(game.get('home_record') or '-'))} ｜ 主場 {escape(str(game.get('home_home_record') or '-'))} ｜ 近10場 {escape(str(game.get('home_last10') or '-'))}</div>
      </div>
    </div>

    <div class="tags-row">{_build_fatigue_tags_html(game)}</div>

    <div class="section-title">球隊 vs 球隊 進階效率與四要素對比</div>
    <table>
      <thead>
        <tr>
          <th class="left" style="width:36%;">客觀數據指標</th>
          <th style="width:32%;">客隊：{away_s}</th>
          <th style="width:32%;">主隊：{home_s}</th>
        </tr>
      </thead>
      <tbody>{comp_rows_html}</tbody>
    </table>

    <div class="section-title">市場盤口對照與歷史過盤／大小分趨勢</div>
    <table>
      <thead>
        <tr>
          <th class="left">數據來源</th>
          <th>主隊讓分線</th>
          <th>主 / 客賠率</th>
          <th>大小分線</th>
          <th>大 / 小賠率</th>
        </tr>
      </thead>
      <tbody>{bm_rows_html}</tbody>
    </table>
    {snap_html}

    <div class="box" style="margin-top:6px;">
      <h4>近期得失分分布與歷史過盤／大小分統計（本機 SQLite 快照）</h4>
      <div style="margin-bottom:4px;">{_format_trend_summary(away_trends, f"客隊 {away_s}")}</div>
      <div>{_format_trend_summary(home_trends, f"主隊 {home_s}")}</div>
    </div>

    <div class="section-title">傷病名單狀態回報（ESPN 公開資訊）</div>
    <div class="grid-2">
      <div class="box">
        <h4>客隊：{away_s} 傷病名單</h4>
        <div>{_inj_list_html(away_inj)}</div>
      </div>
      <div class="box">
        <h4>主隊：{home_s} 傷病名單</h4>
        <div>{_inj_list_html(home_inj)}</div>
      </div>
    </div>

    {model_html}

    <div class="footer">
      <span>免責聲明：本報表所載之即時比分、進階效率、歷史統計與模型指標僅供運動賽事數據研究與客觀參考，不含任何保證或投注建議。</span>
      <span>{escape(config.APP_TITLE)} v{escape(config.APP_VERSION)}</span>
    </div>
  </div>
</body>
</html>
"""


def build_daily_slate_a4_html(
    games: list[dict[str, Any]],
    *,
    title: str = "當日重點賽事客觀數據情報總覽",
    trends_by_abbr: dict[str, dict[str, Any]] | None = None,
) -> str:
    """產出當日全部／重點賽事 A4 單頁總覽 HTML 情報表。"""
    now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M (台灣時間)")
    trends_by_abbr = trends_by_abbr or {}

    rows_html: list[str] = []
    for g in games:
        raw = g.get("raw") or {}
        a_s = escape(str(raw.get("away_short") or g.get("away_team") or ""))
        h_s = escape(str(raw.get("home_short") or g.get("home_team") or ""))
        time_txt = escape(str(g.get("start_time_tw") or "").replace(" (台灣時間)", ""))
        rec_txt = f"{a_s} {escape(str(g.get('away_record') or '-'))} (客{escape(str(g.get('away_away_record') or '-'))})<br>{h_s} {escape(str(g.get('home_record') or '-'))} (主{escape(str(g.get('home_home_record') or '-'))})"

        fat_parts: list[str] = []
        if g.get("away_b2b"):
            fat_parts.append(f"<span class='tag dark'>{a_s} B2B</span>")
        if g.get("home_b2b"):
            fat_parts.append(f"<span class='tag dark'>{h_s} B2B</span>")
        if raw.get("away_3in4"):
            fat_parts.append(f"<span class='tag warn'>{a_s} 4天3戰</span>")
        if raw.get("home_3in4"):
            fat_parts.append(f"<span class='tag warn'>{h_s} 4天3戰</span>")
        a_r, h_r = raw.get("away_rest_days"), raw.get("home_rest_days")
        a_7, h_7 = raw.get("away_games_7d"), raw.get("home_games_7d")
        fat_parts.append(f"休 {a_r if a_r is not None else '-'}/{h_r if h_r is not None else '-'}天 ｜ 7天 {a_7 if a_7 is not None else '-'}/{h_7 if h_7 is not None else '-'}場")

        sp_txt = _fmt(g.get("ref_spread"), signed=True, fallback="--")
        ou_txt = _fmt(g.get("ref_over_under"), fallback="--")
        diff_txt = f"{a_s} {_fmt(raw.get('away_point_diff'), signed=True, fallback='--')} / {h_s} {_fmt(raw.get('home_point_diff'), signed=True, fallback='--')}"

        inj_cnt = len(g.get("injuries") or [])
        out_names = [
            f"{x.get('team', '')}{x.get('player', '')}"
            for x in (g.get("injuries") or [])
            if str(x.get("status", "")) in ("缺陣", "出戰成疑") or str(x.get("status_en", "")).lower() in ("out", "questionable")
        ][:2]
        inj_txt = f"{inj_cnt} 筆" + (f"<br><span class='muted'>{escape('、'.join(out_names))}</span>" if out_names else "")

        rows_html.append(
            f"<tr>"
            f"<td class='left'><b>{a_s} @ {h_s}</b><br><span class='muted'>{time_txt}</span></td>"
            f"<td class='left'>{rec_txt}</td>"
            f"<td class='left'>{' '.join(fat_parts)}</td>"
            f"<td>{diff_txt}</td>"
            f"<td>主讓 {sp_txt}<br>總分 {ou_txt}</td>"
            f"<td class='left'>{inj_txt}</td>"
            f"</tr>"
        )

    body_rows = "".join(rows_html) if rows_html else "<tr><td colspan='6' class='muted'>目前無賽事資料</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <title>{escape(title)}</title>
  <style>{_COMMON_CSS}</style>
</head>
<body>
  <div class="toolbar no-print">
    <span style="font-weight:700;color:#374151;">📑 當日賽事 A4 總覽情報表（共 {len(games)} 場）</span>
    <button class="btn-print" onclick="window.print()">🖨️ 列印 / 另存 A4 PDF</button>
  </div>
  <div class="sheet">
    <div class="header">
      <div>
        <div class="header-title">{escape(title)}</div>
        <div class="header-sub">共計 {len(games)} 場賽事 ｜ 報表產生：{now_tw}</div>
      </div>
      <div class="header-badge">客觀數據情報・僅供賽事研究</div>
    </div>

    <table>
      <thead>
        <tr>
          <th class="left" style="width:17%;">對戰 / 時間</th>
          <th class="left" style="width:20%;">戰績與主客分化</th>
          <th class="left" style="width:24%;">賽程疲勞與休兵狀態</th>
          <th style="width:13%;">場均淨勝分</th>
          <th style="width:12%;">基準盤口</th>
          <th class="left" style="width:14%;">傷病重點</th>
        </tr>
      </thead>
      <tbody>{body_rows}</tbody>
    </table>

    <div class="footer">
      <span>免責聲明：本報表所載之即時比分、賽程疲勞與盤口快照僅供賽事數據研究與客觀參考，不構成任何投注建議或獲利保證。</span>
      <span>{escape(config.APP_TITLE)} v{escape(config.APP_VERSION)}</span>
    </div>
  </div>
</body>
</html>
"""


def export_html_to_file(
    html_content: str,
    *,
    filename_prefix: str = "nba_intel_report",
    output_dir: Path | None = None,
) -> Path:
    """將 A4 HTML 情報表輸出至本機 reports/ 資料夾並回傳檔案路徑。"""
    target_dir = output_dir or (config.APP_DIR / "reports")
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(TW_TZ).strftime("%Y%m%d_%H%M%S")
    safe_prefix = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in filename_prefix)
    out_path = target_dir / f"{safe_prefix}_{ts}.html"
    out_path.write_text(html_content, encoding="utf-8")
    return out_path
