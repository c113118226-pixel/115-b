from typing import Any, Dict, List

from .database import get_conn


class StrategyAnalyzer:
    """對應 team-hw4 UML 類別：StrategyAnalyzer（直接從 SQLite 歷史手牌運算真實指標）"""

    ANALYSIS_THRESHOLD = 50

    def __init__(self, player_id: str):
        self.player_id = player_id

    def _fetch_rows(self) -> List[Dict[str, Any]]:
        conn = get_conn()
        rows = conn.execute(
            "SELECT * FROM hand_histories WHERE player_id = ? ORDER BY created_at ASC",
            (self.player_id,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def generate_report(self) -> Dict[str, Any]:
        rows = self._fetch_rows()
        total = len(rows)

        if total == 0:
            return {
                "player_id": self.player_id,
                "total_hands": 0,
                "threshold": self.ANALYSIS_THRESHOLD,
                "analysis_ready": False,
                "metrics": None,
                "radar": None,
                "trend": [],
                "leaks": [],
            }

        wins = sum(1 for r in rows if r["net_result"] > 0)
        vpip_cnt = sum(r["vpip"] for r in rows)
        pfr_cnt = sum(r["pfr"] for r in rows)
        cbet_opp = sum(r["cbet_opp"] for r in rows)
        cbet_cnt = sum(r["cbet"] for r in rows)
        steal_opp = sum(r["steal_opp"] for r in rows)
        steal_cnt = sum(r["steal"] for r in rows)
        sd_seen = sum(r["saw_showdown"] for r in rows)
        sd_won = sum(r["won_showdown"] for r in rows)

        utg_rows = [r for r in rows if r["position"] == "UTG"]
        utg_vpip = (sum(r["vpip"] for r in utg_rows) / len(utg_rows) * 100.0) if utg_rows else 0.0

        rr_faced = sum(r["faced_river_raise"] for r in rows)
        rr_folded = sum(r["folded_river_raise"] for r in rows)
        rr_fold_rate = (rr_folded / rr_faced * 100.0) if rr_faced else 0.0

        total_bb_won = sum(r["net_result"] / max(1, r["big_blind"]) for r in rows)
        bb_per_100 = (total_bb_won / total) * 100.0

        win_rate = (wins / total) * 100.0
        vpip_pct = (vpip_cnt / total) * 100.0
        pfr_pct = (pfr_cnt / total) * 100.0
        pfr_vpip_ratio = (pfr_cnt / vpip_cnt) if vpip_cnt else 0.0
        cbet_pct = (cbet_cnt / cbet_opp * 100.0) if cbet_opp else 0.0
        steal_pct = (steal_cnt / steal_opp * 100.0) if steal_opp else 0.0
        sd_win_pct = (sd_won / sd_seen * 100.0) if sd_seen else 0.0

        # Cumulative chip trend (last 60 hands)
        trend_rows = rows[-60:]
        running = 0
        trend = []
        for idx, r in enumerate(trend_rows, start=1):
            running += r["net_result"]
            trend.append({
                "index": idx,
                "history_id": r["history_id"],
                "net": r["net_result"],
                "cumulative": running,
            })

        # Normalized 0..100 radar scores
        radar = {
            "labels": ["入池率 VPIP", "翻牌前激進度 PFR", "持續下注 C-Bet", "攤牌勝率", "偷盲率 Steal"],
            "player": [
                round(min(100, vpip_pct * 2.5), 1),
                round(min(100, pfr_pct * 3.0), 1),
                round(min(100, cbet_pct), 1),
                round(min(100, sd_win_pct), 1),
                round(min(100, steal_pct), 1),
            ],
            "benchmark_tag": [55, 58, 62, 50, 48],
        }

        # Dynamic rule-based Leak diagnosis from real metrics
        leaks = []
        if utg_rows and utg_vpip > 22.0:
            leaks.append({
                "severity": "high",
                "title": "Leak #1 · 前位（UTG）位置意識",
                "detail": f"前位（UTG）樣本 {len(utg_rows)} 局，入池率達 {utg_vpip:.1f}%，高於建議區間 14–18%。邊緣起手牌在多人底池容易陷入負 EV。",
                "advice": "建議：收緊 UTG 起手牌範圍，僅保留大對子、AQ+ 與高品質連張同花。",
            })
        elif vpip_pct > 27.0:
            leaks.append({
                "severity": "high",
                "title": "Leak #1 · 整體入池過寬",
                "detail": f"目前整體 VPIP 為 {vpip_pct:.1f}%，高於 TAG（緊兇）基準約 22–24%。",
                "advice": "建議：減少在不利位置跟注弱同花與雜色連牌。",
            })

        if rr_faced >= 3 and rr_fold_rate < 40.0:
            leaks.append({
                "severity": "medium",
                "title": "Leak #2 · 河牌價值保護",
                "detail": f"面對河牌加註 {rr_faced} 次中，棄牌率僅 {rr_fold_rate:.1f}%（低於場均 46%）。弱一對或中對容易過度跟注損失籌碼。",
                "advice": "建議：河牌遇到大於 70% 底池的加註時，除非持有堅果或關鍵阻隔牌，優先棄掉邊緣攤牌手。",
            })
        elif pfr_vpip_ratio < 0.65 and vpip_cnt >= 5:
            leaks.append({
                "severity": "medium",
                "title": "Leak #2 · 翻牌前過於被動",
                "detail": f"PFR / VPIP 比值為 {pfr_vpip_ratio:.2f}（建議 0.70–0.85），代表跟注過多、主動加註不足。",
                "advice": "建議：將部分跟注手轉化為 3-Bet 或主動開池，爭取底池主導權。",
            })

        if not leaks:
            leaks.append({
                "severity": "low",
                "title": "整體風格穩定 · 無明顯重大漏洞",
                "detail": f"目前 VPIP {vpip_pct:.1f}% / PFR {pfr_pct:.1f}%（比值 {pfr_vpip_ratio:.2f}），持續下注率 {cbet_pct:.1f}%。",
                "advice": "建議：持續累積對局樣本並觀察不同盲注級別的 BB/100 變化。",
            })

        return {
            "player_id": self.player_id,
            "total_hands": total,
            "threshold": self.ANALYSIS_THRESHOLD,
            "analysis_ready": total >= self.ANALYSIS_THRESHOLD,
            "metrics": {
                "win_rate": round(win_rate, 1),
                "bb_per_100": round(bb_per_100, 1),
                "vpip": round(vpip_pct, 1),
                "pfr": round(pfr_pct, 1),
                "pfr_vpip_ratio": round(pfr_vpip_ratio, 2),
                "cbet": round(cbet_pct, 1),
                "steal": round(steal_pct, 1),
                "showdown_win_rate": round(sd_win_pct, 1),
                "utg_vpip": round(utg_vpip, 1),
                "river_raise_fold_rate": round(rr_fold_rate, 1),
                "total_net": sum(r["net_result"] for r in rows),
            },
            "radar": radar,
            "trend": trend,
            "leaks": leaks,
        }
