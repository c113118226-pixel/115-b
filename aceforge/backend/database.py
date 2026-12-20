import hashlib
import hmac
import json
import os
import random
import secrets
import sqlite3
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("ACEFORGE_DB_PATH", os.path.join(BASE_DIR, "aceforge.db"))

RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
SUITS = ["s", "h", "d", "c"]
SUIT_SYMBOL = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return hmac.compare_digest(digest, expected)


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS players (
        player_id TEXT PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        chips INTEGER NOT NULL DEFAULT 15000,
        is_admin INTEGER NOT NULL DEFAULT 0,
        last_daily_reward TEXT,
        created_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        player_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players(player_id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS rooms (
        room_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        small_blind INTEGER NOT NULL,
        big_blind INTEGER NOT NULL,
        buy_in INTEGER NOT NULL,
        max_players INTEGER NOT NULL DEFAULT 6,
        password_hash TEXT,
        tag TEXT DEFAULT '即時對戰',
        accent TEXT DEFAULT 'from-emerald-400 to-teal-500',
        is_default INTEGER NOT NULL DEFAULT 0,
        created_by TEXT,
        created_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS hand_histories (
        history_id TEXT PRIMARY KEY,
        game_id TEXT NOT NULL,
        room_id TEXT NOT NULL,
        room_name TEXT NOT NULL,
        blinds TEXT NOT NULL,
        big_blind INTEGER NOT NULL,
        player_id TEXT NOT NULL,
        position TEXT NOT NULL,
        hole_cards TEXT NOT NULL,
        community_cards TEXT NOT NULL,
        actions_log TEXT NOT NULL,
        events TEXT NOT NULL,
        winner_name TEXT NOT NULL,
        win_hand_name TEXT NOT NULL,
        pot INTEGER NOT NULL,
        hero_invested INTEGER NOT NULL,
        net_result INTEGER NOT NULL,
        vpip INTEGER NOT NULL DEFAULT 0,
        pfr INTEGER NOT NULL DEFAULT 0,
        cbet_opp INTEGER NOT NULL DEFAULT 0,
        cbet INTEGER NOT NULL DEFAULT 0,
        steal_opp INTEGER NOT NULL DEFAULT 0,
        steal INTEGER NOT NULL DEFAULT 0,
        saw_showdown INTEGER NOT NULL DEFAULT 0,
        won_showdown INTEGER NOT NULL DEFAULT 0,
        faced_river_raise INTEGER NOT NULL DEFAULT 0,
        folded_river_raise INTEGER NOT NULL DEFAULT 0,
        rng_seed TEXT NOT NULL,
        rng_commit_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players(player_id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS chip_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        player_id TEXT NOT NULL,
        delta INTEGER NOT NULL,
        reason TEXT NOT NULL,
        balance_after INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )
    """)

    # Seed default rooms
    default_rooms = [
        ("novice", "新手場", 10, 20, 2000, 6, None, "適合熱身", "from-emerald-400 to-teal-500", 1, "system"),
        ("mid", "進階場", 50, 100, 5000, 6, None, "中等波動", "from-sky-400 to-indigo-500", 1, "system"),
        ("high", "高手場", 100, 200, 10000, 6, None, "高風險高報酬", "from-amber-400 to-orange-500", 1, "system"),
    ]
    for r in default_rooms:
        cur.execute("""
        INSERT OR IGNORE INTO rooms
        (room_id, name, small_blind, big_blind, buy_in, max_players, password_hash, tag, accent, is_default, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (*r, now_iso()))

    # Seed demo accounts
    demo_users = [
        ("AF-0921", "demo", "demo1234", 15000, 0),
        ("AF-0001", "admin", "admin1234", 50000, 1),
        ("AF-0922", "alice", "alice1234", 12000, 0),
    ]
    for pid, uname, pwd, chips, is_admin in demo_users:
        cur.execute("""
        INSERT OR IGNORE INTO players (player_id, username, password_hash, chips, is_admin, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (pid, uname, hash_password(pwd), chips, is_admin, now_iso()))

    conn.commit()

    # Seed 60 realistic hands for the demo account if none exist
    count = cur.execute("SELECT COUNT(*) FROM hand_histories WHERE player_id = ?", ("AF-0921",)).fetchone()[0]
    conn.close()
    if count == 0:
        seed_sample_hands("AF-0921", "demo", 60)


def _fmt_card(c: Dict[str, str]) -> str:
    return f"{c['r']}{SUIT_SYMBOL[c['s']]}"


def seed_sample_hands(player_id: str, username: str, num_hands: int = 55) -> int:
    """產生結構真實的範例歷史牌局，讓 StrategyAnalyzer 能從 SQLite 實際運算指標。"""
    rng = random.Random(20261219 + sum(ord(ch) for ch in player_id))
    conn = get_conn()
    cur = conn.cursor()

    existing = cur.execute("SELECT COUNT(*) FROM hand_histories WHERE player_id = ?", (player_id,)).fetchone()[0]
    positions = ["UTG", "CO", "BTN", "SB", "BB"]
    room_choices = [
        ("novice", "新手場", "10 / 20", 20),
        ("mid", "進階場", "50 / 100", 100),
        ("high", "高手場", "100 / 200", 200),
    ]
    opponents = ["幽靈", "AceHunter", "冰山"]
    win_hands = ["一對 A", "兩對（A 與 K）", "順子（Q 高牌）", "同花（A 高牌）", "三條 8", "葫蘆（K 帶 7）", "高牌 A"]

    base_ts = int(datetime.now(timezone.utc).timestamp()) - num_hands * 360

    for idx in range(num_hands):
        hand_seq = existing + idx + 1
        history_id = f"HH-{88000 + hand_seq:05d}"
        game_id = f"GM-{10000 + hand_seq:05d}"
        room_id, room_name, blinds, bb = rng.choice(room_choices)
        pos = rng.choice(positions)

        deck = [{"r": r, "s": s} for s in SUITS for r in RANKS]
        rng.shuffle(deck)
        hole = deck[:2]
        community = deck[2:7]

        # Realistic poker tendencies with slight UTG loose & river call leaks
        if pos == "UTG":
            vpip = 1 if rng.random() < 0.34 else 0
        elif pos in ("CO", "BTN"):
            vpip = 1 if rng.random() < 0.30 else 0
        else:
            vpip = 1 if rng.random() < 0.24 else 0

        pfr = 1 if (vpip and rng.random() < 0.72) else 0
        steal_opp = 1 if pos in ("CO", "BTN", "SB") else 0
        steal = 1 if (steal_opp and pfr and rng.random() < 0.65) else 0
        cbet_opp = 1 if pfr else 0
        cbet = 1 if (cbet_opp and rng.random() < 0.70) else 0

        faced_river_raise = 1 if (vpip and rng.random() < 0.22) else 0
        folded_river_raise = 1 if (faced_river_raise and rng.random() < 0.28) else 0

        saw_showdown = 1 if (vpip and not folded_river_raise and rng.random() < 0.55) else 0
        won_showdown = 1 if (saw_showdown and rng.random() < 0.56) else 0

        opp = rng.choice(opponents)
        if not vpip:
            net_result = -int(bb * (1 if pos == "BB" else (0.5 if pos == "SB" else 0)))
            hero_invested = abs(net_result)
            pot = int(bb * 2.5)
            winner_name = opp
            win_hand_name = "對手棄牌勝出"
            actions_log = {
                "preflop": [f"{pos} {username} Fold", f"CO {opp} Raise {bb * 2}", f"{opp} 贏得底池 {pot}"],
                "flop": ["—"],
                "turn": ["—"],
                "river": ["—"],
            }
            events = [
                {"street": "preflop", "actor": username, "action": "fold", "amount": 0, "pot": pot, "board_count": 0, "text": f"{pos} {username} Fold"},
                {"street": "preflop", "actor": opp, "action": "win", "amount": pot, "pot": pot, "board_count": 0, "text": f"{opp} 收走盲注底池 ${pot}"},
            ]
        else:
            hero_invested = int(bb * rng.uniform(2.0, 7.5))
            if won_showdown or (not saw_showdown and not folded_river_raise and rng.random() < 0.58):
                pot = hero_invested * 2 + int(bb * 1.5)
                net_result = pot - hero_invested
                winner_name = username
                win_hand_name = rng.choice(win_hands)
            else:
                pot = hero_invested * 2
                net_result = -hero_invested
                winner_name = opp
                win_hand_name = rng.choice(win_hands)

            bet1 = int(bb * 2.5)
            bet2 = int(bb * 2.0)
            bet3 = int(bb * 3.0)
            actions_log = {
                "preflop": [
                    f"{pos} {username} {'Raise' if pfr else 'Call'} {bet1}",
                    f"{opp} Call {bet1}",
                ],
                "flop": [
                    f"發出翻牌 {_fmt_card(community[0])} {_fmt_card(community[1])} {_fmt_card(community[2])}",
                    f"{username} {'C-Bet' if cbet else 'Check'} {bet2 if cbet else ''}".strip(),
                    f"{opp} Call {bet2}" if cbet else f"{opp} Check",
                ],
                "turn": [
                    f"發出轉牌 {_fmt_card(community[3])}",
                    f"{username} Check",
                    f"{opp} Bet {bet2}",
                    f"{username} Call {bet2}",
                ],
                "river": [
                    f"發出河牌 {_fmt_card(community[4])}",
                    f"{opp} {'Raise' if faced_river_raise else 'Check'} {bet3 if faced_river_raise else ''}".strip(),
                    f"{username} {'Fold' if folded_river_raise else 'Call'}",
                    f"{winner_name} 以「{win_hand_name}」贏得底池 ${pot}",
                ],
            }
            events = [
                {"street": "preflop", "actor": username, "action": "raise" if pfr else "call", "amount": bet1, "pot": bet1 + bb, "board_count": 0, "text": actions_log["preflop"][0]},
                {"street": "preflop", "actor": opp, "action": "call", "amount": bet1, "pot": bet1 * 2, "board_count": 0, "text": actions_log["preflop"][1]},
                {"street": "flop", "actor": "system", "action": "deal", "amount": 0, "pot": bet1 * 2, "board_count": 3, "text": actions_log["flop"][0]},
                {"street": "flop", "actor": username, "action": "bet" if cbet else "check", "amount": bet2 if cbet else 0, "pot": bet1 * 2 + (bet2 if cbet else 0), "board_count": 3, "text": actions_log["flop"][1]},
                {"street": "turn", "actor": "system", "action": "deal", "amount": 0, "pot": bet1 * 2 + bet2 * 2, "board_count": 4, "text": actions_log["turn"][0]},
                {"street": "river", "actor": "system", "action": "deal", "amount": 0, "pot": pot, "board_count": 5, "text": actions_log["river"][0]},
                {"street": "river", "actor": winner_name, "action": "showdown", "amount": pot, "pot": pot, "board_count": 5, "text": actions_log["river"][-1]},
            ]

        seed = hashlib.sha256(f"seed:{history_id}:{player_id}".encode()).hexdigest()
        commit_hash = hashlib.sha256(seed.encode()).hexdigest()
        created_at = datetime.fromtimestamp(base_ts + idx * 360, tz=timezone.utc).isoformat()

        cur.execute("""
        INSERT OR IGNORE INTO hand_histories (
            history_id, game_id, room_id, room_name, blinds, big_blind,
            player_id, position, hole_cards, community_cards, actions_log, events,
            winner_name, win_hand_name, pot, hero_invested, net_result,
            vpip, pfr, cbet_opp, cbet, steal_opp, steal,
            saw_showdown, won_showdown, faced_river_raise, folded_river_raise,
            rng_seed, rng_commit_hash, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            history_id, game_id, room_id, room_name, blinds, bb,
            player_id, pos, json.dumps(hole), json.dumps(community),
            json.dumps(actions_log, ensure_ascii=False), json.dumps(events, ensure_ascii=False),
            winner_name, win_hand_name, pot, hero_invested, net_result,
            vpip, pfr, cbet_opp, cbet, steal_opp, steal,
            saw_showdown, won_showdown, faced_river_raise, folded_river_raise,
            seed, commit_hash, created_at,
        ))

    conn.commit()
    conn.close()
    return num_hands


# ---- Player CRUD ----
def create_player(username: str, password: str) -> Dict[str, Any]:
    conn = get_conn()
    pid = f"AF-{secrets.randbelow(8999) + 1000}"
    while conn.execute("SELECT 1 FROM players WHERE player_id=?", (pid,)).fetchone():
        pid = f"AF-{secrets.randbelow(8999) + 1000}"
    try:
        conn.execute(
            "INSERT INTO players (player_id, username, password_hash, chips, is_admin, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pid, username, hash_password(password), 15000, 0, now_iso()),
        )
        conn.execute(
            "INSERT INTO chip_logs (player_id, delta, reason, balance_after, created_at) VALUES (?, ?, ?, ?, ?)",
            (pid, 15000, "新會員註冊初始籌碼", 15000, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()
    return get_player_by_id(pid)


def authenticate_player(username: str, password: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM players WHERE username = ?", (username,)).fetchone()
    conn.close()
    if not row or not verify_password(password, row["password_hash"]):
        return None
    return _player_dict(row)


def _player_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "player_id": row["player_id"],
        "username": row["username"],
        "chips": row["chips"],
        "is_admin": bool(row["is_admin"]),
        "last_daily_reward": row["last_daily_reward"],
        "created_at": row["created_at"],
    }


def get_player_by_id(player_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM players WHERE player_id = ?", (player_id,)).fetchone()
    conn.close()
    return _player_dict(row) if row else None


def get_player_by_username(username: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM players WHERE username = ?", (username,)).fetchone()
    conn.close()
    return _player_dict(row) if row else None


def create_session(player_id: str) -> str:
    token = secrets.token_urlsafe(32)
    conn = get_conn()
    conn.execute("INSERT INTO sessions (token, player_id, created_at) VALUES (?, ?, ?)", (token, player_id, now_iso()))
    conn.commit()
    conn.close()
    return token


def get_player_by_token(token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    conn = get_conn()
    row = conn.execute("""
        SELECT p.* FROM sessions s
        JOIN players p ON p.player_id = s.player_id
        WHERE s.token = ?
    """, (token,)).fetchone()
    conn.close()
    return _player_dict(row) if row else None


def delete_session(token: str) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()
    conn.close()


def adjust_player_chips(player_id: str, delta: int, reason: str) -> Dict[str, Any]:
    conn = get_conn()
    row = conn.execute("SELECT chips FROM players WHERE player_id = ?", (player_id,)).fetchone()
    if not row:
        conn.close()
        raise ValueError("找不到玩家")
    new_chips = max(0, row["chips"] + delta)
    conn.execute("UPDATE players SET chips = ? WHERE player_id = ?", (new_chips, player_id))
    conn.execute(
        "INSERT INTO chip_logs (player_id, delta, reason, balance_after, created_at) VALUES (?, ?, ?, ?, ?)",
        (player_id, delta, reason, new_chips, now_iso()),
    )
    conn.commit()
    conn.close()
    return get_player_by_id(player_id)


def claim_daily_reward(player_id: str, amount: int = 1000) -> Dict[str, Any]:
    today = date.today().isoformat()
    conn = get_conn()
    row = conn.execute("SELECT chips, last_daily_reward FROM players WHERE player_id = ?", (player_id,)).fetchone()
    if not row:
        conn.close()
        raise ValueError("找不到玩家")
    if row["last_daily_reward"] == today:
        conn.close()
        return {"claimed": False, "message": "今日已領取過每日登入獎勵", "chips": row["chips"]}
    new_chips = row["chips"] + amount
    conn.execute("UPDATE players SET chips = ?, last_daily_reward = ? WHERE player_id = ?", (new_chips, today, player_id))
    conn.execute(
        "INSERT INTO chip_logs (player_id, delta, reason, balance_after, created_at) VALUES (?, ?, ?, ?, ?)",
        (player_id, amount, "每日登入獎勵", new_chips, now_iso()),
    )
    conn.commit()
    conn.close()
    return {"claimed": True, "amount": amount, "chips": new_chips, "message": f"已領取每日獎勵 ${amount:,}"}


# ---- Room CRUD ----
def list_rooms_db() -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM rooms ORDER BY is_default DESC, small_blind ASC").fetchall()
    conn.close()
    return [
        {
            "room_id": r["room_id"],
            "name": r["name"],
            "small_blind": r["small_blind"],
            "big_blind": r["big_blind"],
            "blinds": f"{r['small_blind']} / {r['big_blind']}",
            "buy_in": r["buy_in"],
            "max_players": r["max_players"],
            "is_private": bool(r["password_hash"]),
            "tag": r["tag"],
            "accent": r["accent"],
            "is_default": bool(r["is_default"]),
            "created_by": r["created_by"],
        }
        for r in rows
    ]


def get_room_db(room_id: str) -> Optional[sqlite3.Row]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (room_id,)).fetchone()
    conn.close()
    return row


def create_room_db(name: str, sb: int, bb: int, buy_in: int, max_players: int, password: Optional[str], created_by: str) -> Dict[str, Any]:
    room_id = f"rm-{secrets.token_hex(3)}"
    pwd_hash = hash_password(password) if password else None
    tag = "私人密碼房" if password else "自訂牌桌"
    accent = "from-fuchsia-400 to-purple-500" if password else "from-cyan-400 to-blue-500"
    conn = get_conn()
    conn.execute("""
    INSERT INTO rooms (room_id, name, small_blind, big_blind, buy_in, max_players, password_hash, tag, accent, is_default, created_by, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
    """, (room_id, name, sb, bb, buy_in, max_players, pwd_hash, tag, accent, created_by, now_iso()))
    conn.commit()
    conn.close()
    return next(r for r in list_rooms_db() if r["room_id"] == room_id)




def delete_room_db(room_id: str) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM rooms WHERE room_id = ? AND is_default = 0", (room_id,))
    conn.commit()
    conn.close()

# ---- HandHistory CRUD ----
def save_hand_history(record: Dict[str, Any]) -> None:
    conn = get_conn()
    conn.execute("""
    INSERT INTO hand_histories (
        history_id, game_id, room_id, room_name, blinds, big_blind,
        player_id, position, hole_cards, community_cards, actions_log, events,
        winner_name, win_hand_name, pot, hero_invested, net_result,
        vpip, pfr, cbet_opp, cbet, steal_opp, steal,
        saw_showdown, won_showdown, faced_river_raise, folded_river_raise,
        rng_seed, rng_commit_hash, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        record["history_id"], record["game_id"], record["room_id"], record["room_name"],
        record["blinds"], record["big_blind"], record["player_id"], record["position"],
        json.dumps(record["hole_cards"]), json.dumps(record["community_cards"]),
        json.dumps(record["actions_log"], ensure_ascii=False),
        json.dumps(record["events"], ensure_ascii=False),
        record["winner_name"], record["win_hand_name"], record["pot"],
        record["hero_invested"], record["net_result"],
        record.get("vpip", 0), record.get("pfr", 0),
        record.get("cbet_opp", 0), record.get("cbet", 0),
        record.get("steal_opp", 0), record.get("steal", 0),
        record.get("saw_showdown", 0), record.get("won_showdown", 0),
        record.get("faced_river_raise", 0), record.get("folded_river_raise", 0),
        record["rng_seed"], record["rng_commit_hash"], record.get("created_at", now_iso()),
    ))
    conn.commit()
    conn.close()


def get_player_hands(player_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM hand_histories WHERE player_id = ? ORDER BY created_at DESC LIMIT ?",
        (player_id, limit),
    ).fetchall()
    conn.close()
    return [_hand_dict(r) for r in rows]


def get_hand_detail(history_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM hand_histories WHERE history_id = ?", (history_id,)).fetchone()
    conn.close()
    return _hand_dict(row) if row else None


def _hand_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "history_id": row["history_id"],
        "game_id": row["game_id"],
        "room_id": row["room_id"],
        "room_name": row["room_name"],
        "blinds": row["blinds"],
        "big_blind": row["big_blind"],
        "player_id": row["player_id"],
        "position": row["position"],
        "hole_cards": json.loads(row["hole_cards"]),
        "community_cards": json.loads(row["community_cards"]),
        "actions_log": json.loads(row["actions_log"]),
        "events": json.loads(row["events"]),
        "winner_name": row["winner_name"],
        "win_hand_name": row["win_hand_name"],
        "pot": row["pot"],
        "hero_invested": row["hero_invested"],
        "net_result": row["net_result"],
        "rng_seed": row["rng_seed"],
        "rng_commit_hash": row["rng_commit_hash"],
        "created_at": row["created_at"],
    }


def get_admin_overview() -> Dict[str, Any]:
    conn = get_conn()
    players = [dict(r) for r in conn.execute(
        "SELECT player_id, username, chips, is_admin, last_daily_reward, created_at FROM players ORDER BY created_at ASC"
    ).fetchall()]
    total_hands = conn.execute("SELECT COUNT(*) FROM hand_histories").fetchone()[0]
    total_rooms = conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
    logs = [dict(r) for r in conn.execute(
        "SELECT l.*, p.username FROM chip_logs l LEFT JOIN players p ON p.player_id = l.player_id ORDER BY l.id DESC LIMIT 20"
    ).fetchall()]

    # Simple anomaly detection (matches team-hw1 admin spec)
    anomalies = []
    for p in players:
        pid = p["player_id"]
        stats = conn.execute(
            "SELECT COUNT(*) as cnt, SUM(CASE WHEN ABS(net_result) >= 2000 THEN 1 ELSE 0 END) as swings, AVG(vpip) as vpip FROM hand_histories WHERE player_id = ?",
            (pid,),
        ).fetchone()
        p["hands_played"] = stats["cnt"] or 0
        if p["chips"] >= 40000 and not p["is_admin"]:
            anomalies.append({"player_id": pid, "username": p["username"], "type": "籌碼餘額過高", "detail": f"目前籌碼 ${p['chips']:,}，建議覆核對局紀錄"})
        if (stats["swings"] or 0) >= 3:
            anomalies.append({"player_id": pid, "username": p["username"], "type": "高波動異常", "detail": f"共有 {stats['swings']} 手單局波動超過 $2,000"})

    conn.close()
    return {
        "players": players,
        "total_hands": total_hands,
        "total_rooms": total_rooms,
        "recent_chip_logs": logs,
        "anomalies": anomalies,
    }
