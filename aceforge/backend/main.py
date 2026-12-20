import json
import os
import socket
import time
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .analyzer import StrategyAnalyzer
from .database import (
    adjust_player_chips,
    authenticate_player,
    claim_daily_reward,
    create_player,
    create_room_db,
    create_session,
    delete_room_db,
    delete_session,
    get_admin_overview,
    get_hand_detail,
    get_player_by_id,
    get_player_by_token,
    get_player_by_username,
    get_player_hands,
    get_room_db,
    init_db,
    list_rooms_db,
    seed_sample_hands,
    verify_password,
)
from .game_engine import RoomManager, verify_rng_commit
from .models import (
    ActionRequest,
    AdminChipAdjustRequest,
    CreateRoomRequest,
    JoinRoomRequest,
    LoginRequest,
    RegisterRequest,
    VerifyRngRequest,
)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_INDEX = os.path.join(BASE_DIR, "frontend", "index.html")

app = FastAPI(
    title="AceForge 線上德州撲克對戰與策略分析平台 API",
    version="1.0.0",
    description="對應系統分析與設計 UML 類別：Player / Room / PokerGame / HandHistory / StrategyAnalyzer",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

room_manager = RoomManager()


class ConnectionManager:
    """管理 WebSocket 房間連線，即時廣播各玩家獨立視角狀態。"""

    def __init__(self) -> None:
        self.rooms: Dict[str, List[Dict[str, Any]]] = {}

    async def connect(self, room_id: str, ws: WebSocket, player: Dict[str, Any]) -> None:
        await ws.accept()
        self.rooms.setdefault(room_id, [])
        self.rooms[room_id].append({"ws": ws, "player_id": player["player_id"], "username": player["username"]})

    def disconnect(self, room_id: str, ws: WebSocket) -> None:
        if room_id in self.rooms:
            self.rooms[room_id] = [c for c in self.rooms[room_id] if c["ws"] is not ws]

    async def broadcast_game(self, room_id: str) -> None:
        game = room_manager.get_game(room_id)
        if not game or room_id not in self.rooms:
            return
        dead = []
        for entry in self.rooms[room_id]:
            try:
                p = get_player_by_id(entry["player_id"])
                payload = {
                    "type": "game_state",
                    "game": game.to_public_state(entry["player_id"]),
                    "bankroll": p["chips"] if p else 0,
                    "members": room_manager.list_member_names(room_id),
                }
                await entry["ws"].send_text(json.dumps(payload, ensure_ascii=False))
            except Exception:
                dead.append(entry["ws"])
        for ws in dead:
            self.disconnect(room_id, ws)


ws_manager = ConnectionManager()


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    ip = get_lan_ip()
    port = int(os.environ.get("ACEFORGE_PORT", "8000"))
    print("=" * 56)
    print(f"  AceForge 本機網址:     http://127.0.0.1:{port}")
    print(f"  同網路其他裝置網址:   http://{ip}:{port}")
    print(f"  後端 Swagger API:     http://127.0.0.1:{port}/docs")
    print("=" * 56)


def get_current_player(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    player = get_player_by_token(token) if token else None
    if not player:
        raise HTTPException(status_code=401, detail="請先登入帳號")
    return player


def _room_meta_from_row(row) -> Dict[str, Any]:
    return {
        "room_id": row["room_id"],
        "name": row["name"],
        "small_blind": row["small_blind"],
        "big_blind": row["big_blind"],
        "blinds": f"{row['small_blind']} / {row['big_blind']}",
        "buy_in": row["buy_in"],
        "max_players": row["max_players"],
        "is_private": bool(row["password_hash"]),
    }


# ---- Frontend Static Entry ----
@app.get("/")
def serve_index():
    return FileResponse(FRONTEND_INDEX)


@app.get("/api/health")
def health():
    t0 = time.perf_counter()
    rooms = list_rooms_db()
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "status": "ok",
        "server_time": int(time.time() * 1000),
        "db_latency_ms": elapsed_ms,
        "rooms_count": len(rooms),
    }




def get_lan_ip() -> str:
    """偵測本機區域網路 IPv4 位址，方便同 Wi-Fi 其他裝置直接連線。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            ip = "127.0.0.1"
    finally:
        s.close()
    return ip


@app.get("/api/network-info")
def network_info():
    ip = get_lan_ip()
    port = int(os.environ.get("ACEFORGE_PORT", "8000"))
    return {
        "lan_ip": ip,
        "port": port,
        "local_url": f"http://127.0.0.1:{port}",
        "lan_url": f"http://{ip}:{port}",
    }


# ---- Auth / Player ----
@app.post("/api/auth/register")
def register(req: RegisterRequest):
    if get_player_by_username(req.username.strip()):
        raise HTTPException(status_code=400, detail="帳號名稱已被使用")
    player = create_player(req.username.strip(), req.password)
    token = create_session(player["player_id"])
    return {"token": token, "player": player}


@app.post("/api/auth/login")
def login(req: LoginRequest):
    player = authenticate_player(req.username.strip(), req.password)
    if not player:
        raise HTTPException(status_code=401, detail="帳號或密碼錯誤")
    token = create_session(player["player_id"])
    return {"token": token, "player": player}


@app.post("/api/auth/logout")
def logout(authorization: Optional[str] = Header(None)):
    if authorization and authorization.lower().startswith("bearer "):
        delete_session(authorization[7:].strip())
    return {"ok": True}


@app.get("/api/auth/me")
def me(player: Dict[str, Any] = Depends(get_current_player)):
    hands = get_player_hands(player["player_id"], limit=500)
    return {
        "player": player,
        "hands_count": len(hands),
    }


@app.post("/api/player/daily-reward")
def daily_reward(player: Dict[str, Any] = Depends(get_current_player)):
    return claim_daily_reward(player["player_id"], 1000)


# ---- Rooms ----
@app.get("/api/rooms")
def list_rooms():
    rooms = list_rooms_db()
    for r in rooms:
        cnt = room_manager.member_count(r["room_id"])
        r["active_humans"] = cnt
        r["members"] = room_manager.list_member_names(r["room_id"])
        r["players_label"] = f"{cnt} / {r['max_players']}"
    return {"rooms": rooms}


@app.post("/api/rooms")
def create_room(req: CreateRoomRequest, player: Dict[str, Any] = Depends(get_current_player)):
    if req.big_blind < req.small_blind:
        raise HTTPException(status_code=400, detail="大盲注必須大於等於小盲注")
    room = create_room_db(
        name=req.name.strip(),
        sb=req.small_blind,
        bb=req.big_blind,
        buy_in=req.buy_in,
        max_players=req.max_players,
        password=req.password.strip() if req.password else None,
        created_by=player["player_id"],
    )
    return {"room": room}




@app.delete("/api/rooms/{room_id}")
async def delete_room(room_id: str, player: Dict[str, Any] = Depends(get_current_player)):
    row = get_room_db(room_id)
    if not row:
        raise HTTPException(status_code=404, detail="找不到此房間")
    if row["is_default"]:
        raise HTTPException(status_code=400, detail="系統預設房間無法刪除")
    if row["created_by"] != player["player_id"] and not player["is_admin"]:
        raise HTTPException(status_code=403, detail="僅房主或管理員可刪除此房間")
    delete_room_db(room_id)
    room_manager.delete_room(room_id)
    if room_id in ws_manager.rooms:
        for entry in list(ws_manager.rooms[room_id]):
            try:
                await entry["ws"].send_text(json.dumps({"type": "error", "message": "此房間已被房主或管理員刪除"}, ensure_ascii=False))
                await entry["ws"].close()
            except Exception:
                pass
        ws_manager.rooms.pop(room_id, None)
    return {"ok": True, "room_id": room_id}


@app.post("/api/rooms/{room_id}/join")
async def join_room(room_id: str, req: JoinRoomRequest, player: Dict[str, Any] = Depends(get_current_player)):
    row = get_room_db(room_id)
    if not row:
        raise HTTPException(status_code=404, detail="找不到此房間")
    if row["password_hash"]:
        if not req.password or not verify_password(req.password, row["password_hash"]):
            raise HTTPException(status_code=403, detail="私人房密碼錯誤")
    if player["chips"] < row["big_blind"] * 2:
        raise HTTPException(status_code=400, detail="籌碼不足，請先領取每日獎勵或請管理員補籌碼")

    room_manager.join_room(room_id, player)
    meta = _room_meta_from_row(row)
    game = room_manager.get_game(room_id)
    if not game or game.status == "finished":
        game = room_manager.start_hand(meta, player)
    await ws_manager.broadcast_game(room_id)
    return {
        "room": meta,
        "game": game.to_public_state(player["player_id"]),
        "members": room_manager.list_member_names(room_id),
    }


@app.post("/api/rooms/{room_id}/start")
async def start_hand(room_id: str, player: Dict[str, Any] = Depends(get_current_player)):
    row = get_room_db(room_id)
    if not row:
        raise HTTPException(status_code=404, detail="找不到此房間")
    meta = _room_meta_from_row(row)
    game = room_manager.start_hand(meta, player)
    await ws_manager.broadcast_game(room_id)
    return {"game": game.to_public_state(player["player_id"])}


@app.post("/api/rooms/{room_id}/action")
async def perform_action(room_id: str, req: ActionRequest, player: Dict[str, Any] = Depends(get_current_player)):
    game = room_manager.get_game(room_id)
    if not game:
        raise HTTPException(status_code=404, detail="目前沒有進行中的牌局")
    try:
        game.process_bet(player["player_id"], req.action, req.amount)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    await ws_manager.broadcast_game(room_id)
    updated_player = get_player_by_id(player["player_id"])
    return {
        "game": game.to_public_state(player["player_id"]),
        "player": updated_player,
    }


# ---- History & RNG Verification ----
@app.get("/api/history")
def list_history(player: Dict[str, Any] = Depends(get_current_player)):
    hands = get_player_hands(player["player_id"], limit=100)
    return {"hands": hands, "total": len(hands)}


@app.get("/api/history/{history_id}")
def history_detail(history_id: str, player: Dict[str, Any] = Depends(get_current_player)):
    h = get_hand_detail(history_id)
    if not h:
        raise HTTPException(status_code=404, detail="找不到該筆牌局紀錄")
    return {"hand": h}


@app.post("/api/history/verify-rng")
def verify_rng(req: VerifyRngRequest):
    return verify_rng_commit(req.seed, req.commit_hash)


# ---- Strategy Analyzer ----
@app.get("/api/analyzer/me")
def analyze_me(player: Dict[str, Any] = Depends(get_current_player)):
    report = StrategyAnalyzer(player["player_id"]).generate_report()
    return report


@app.post("/api/analyzer/seed-demo")
def seed_demo_for_me(player: Dict[str, Any] = Depends(get_current_player)):
    added = seed_sample_hands(player["player_id"], player["username"], 50)
    report = StrategyAnalyzer(player["player_id"]).generate_report()
    return {"added": added, "report": report}


# ---- Admin ----
@app.get("/api/admin/overview")
def admin_overview(player: Dict[str, Any] = Depends(get_current_player)):
    if not player["is_admin"]:
        raise HTTPException(status_code=403, detail="需要管理員權限（demo 可登入 admin / admin1234）")
    return get_admin_overview()


@app.post("/api/admin/adjust-chips")
def admin_adjust_chips(req: AdminChipAdjustRequest, player: Dict[str, Any] = Depends(get_current_player)):
    if not player["is_admin"]:
        raise HTTPException(status_code=403, detail="需要管理員權限")
    try:
        updated = adjust_player_chips(req.player_id, req.delta, req.reason or "管理員調整")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"player": updated}


# ---- WebSocket Real-time Sync ----
@app.websocket("/ws/rooms/{room_id}")
async def websocket_room(ws: WebSocket, room_id: str, token: Optional[str] = Query(None)):
    player = get_player_by_token(token) if token else None
    if not player:
        await ws.close(code=4401)
        return
    await ws_manager.connect(room_id, ws, player)
    room_manager.join_room(room_id, player)

    game = room_manager.get_game(room_id)
    if game:
        await ws.send_text(json.dumps({
            "type": "game_state",
            "game": game.to_public_state(player["player_id"]),
            "bankroll": get_player_by_id(player["player_id"])["chips"],
            "members": room_manager.list_member_names(room_id),
        }, ensure_ascii=False))

    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype == "ping":
                await ws.send_text(json.dumps({"type": "pong", "ts": msg.get("ts")}))
            elif mtype == "action":
                g = room_manager.get_game(room_id)
                if g and g.status == "playing":
                    try:
                        g.process_bet(player["player_id"], msg.get("action"), msg.get("amount"))
                        await ws_manager.broadcast_game(room_id)
                    except ValueError as exc:
                        await ws.send_text(json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False))
            elif mtype == "start_hand":
                row = get_room_db(room_id)
                if row:
                    room_manager.start_hand(_room_meta_from_row(row), player)
                    await ws_manager.broadcast_game(room_id)
    except WebSocketDisconnect:
        ws_manager.disconnect(room_id, ws)
