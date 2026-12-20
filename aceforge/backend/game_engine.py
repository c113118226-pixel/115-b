import hashlib
import itertools
import secrets
from typing import Any, Dict, List, Optional, Tuple

from .database import (
    RANKS,
    SUITS,
    SUIT_SYMBOL,
    adjust_player_chips,
    get_player_by_id,
    save_hand_history,
)

RANK_VAL = {
    "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7,
    "8": 8, "9": 9, "10": 10, "T": 10, "J": 11, "Q": 12, "K": 13, "A": 14,
}
VAL_NAME = {
    2: "2", 3: "3", 4: "4", 5: "5", 6: "6", 7: "7",
    8: "8", 9: "9", 10: "10", 11: "J", 12: "Q", 13: "K", 14: "A",
}

BOT_PROFILES = [
    {"id": "bot-ghost", "name": "幽靈", "stack": 3500},
    {"id": "bot-ace", "name": "AceHunter", "stack": 5400},
    {"id": "bot-ice", "name": "冰山", "stack": 2900},
]

POSITION_ORDER = ["BTN", "SB", "BB", "UTG", "MP", "CO"]


def card_str(c: Dict[str, str]) -> str:
    return f"{c['r']}{SUIT_SYMBOL[c['s']]}"


def create_provably_fair_deck(seed: Optional[str] = None) -> Tuple[List[Dict[str, str]], str, str]:
    """密碼學安全 RNG 洗牌 + SHA-256 commit-reveal。"""
    if seed is None:
        seed = secrets.token_hex(32)
    commit_hash = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    deck = [{"r": r, "s": s} for s in SUITS for r in RANKS]
    for i in range(len(deck) - 1, 0, -1):
        h = hashlib.sha256(f"{seed}:{i}".encode("utf-8")).digest()
        j = int.from_bytes(h[:4], "big") % (i + 1)
        deck[i], deck[j] = deck[j], deck[i]
    return deck, seed, commit_hash


def verify_rng_commit(seed: str, commit_hash: str) -> Dict[str, Any]:
    recomputed = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    valid = secrets.compare_digest(recomputed, commit_hash.strip().lower())
    return {
        "valid": valid,
        "commit_hash": commit_hash,
        "recomputed_hash": recomputed,
        "message": "驗證通過：此 Seed 的 SHA-256 雜湊值與開局承諾完全相符" if valid else "驗證失敗：雜湊值不相符",
    }


def evaluate_5(cards: List[Dict[str, str]]) -> Tuple[Tuple[int, ...], str]:
    vals = sorted((RANK_VAL[c["r"]] for c in cards), reverse=True)
    is_flush = len({c["s"] for c in cards}) == 1
    is_wheel = vals == [14, 5, 4, 3, 2]
    is_straight = is_wheel or (len(set(vals)) == 5 and vals[0] - vals[4] == 4)
    straight_high = 5 if is_wheel else vals[0]

    counts: Dict[int, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    groups = sorted(counts.items(), key=lambda x: (x[1], x[0]), reverse=True)

    if is_flush and is_straight:
        name = "皇家同花順" if straight_high == 14 else f"同花順（{VAL_NAME[straight_high]} 高牌）"
        return (8, straight_high), name
    if groups[0][1] == 4:
        return (7, groups[0][0], groups[1][0]), f"四條 {VAL_NAME[groups[0][0]]}"
    if groups[0][1] == 3 and groups[1][1] == 2:
        return (6, groups[0][0], groups[1][0]), f"葫蘆（{VAL_NAME[groups[0][0]]} 帶 {VAL_NAME[groups[1][0]]}）"
    if is_flush:
        return (5, *vals), f"同花（{VAL_NAME[vals[0]]} 高牌）"
    if is_straight:
        return (4, straight_high), f"順子（{VAL_NAME[straight_high]} 高牌）"
    if groups[0][1] == 3:
        kickers = [g[0] for g in groups[1:]]
        return (3, groups[0][0], *kickers), f"三條 {VAL_NAME[groups[0][0]]}"
    if groups[0][1] == 2 and groups[1][1] == 2:
        high_p, low_p = sorted([groups[0][0], groups[1][0]], reverse=True)
        kicker = groups[2][0]
        return (2, high_p, low_p, kicker), f"兩對（{VAL_NAME[high_p]} 與 {VAL_NAME[low_p]}）"
    if groups[0][1] == 2:
        kickers = [g[0] for g in groups[1:]]
        return (1, groups[0][0], *kickers), f"一對 {VAL_NAME[groups[0][0]]}"
    return (0, *vals), f"高牌 {VAL_NAME[vals[0]]}"


def evaluate_7(cards: List[Dict[str, str]]) -> Tuple[Tuple[int, ...], str]:
    best_score: Tuple[int, ...] = (-1,)
    best_name = ""
    for combo in itertools.combinations(cards, 5):
        score, name = evaluate_5(list(combo))
        if score > best_score:
            best_score = score
            best_name = name
    return best_score, best_name


class PokerGame:
    """對應 team-hw4 UML 類別：PokerGame"""

    def __init__(self, room_meta: Dict[str, Any], human_players: List[Dict[str, Any]], hand_counter: int):
        self.room_id = room_meta["room_id"]
        self.room_name = room_meta["name"]
        self.small_blind = room_meta["small_blind"]
        self.big_blind = room_meta["big_blind"]
        self.blinds_str = f"{self.small_blind} / {self.big_blind}"
        self.buy_in = room_meta["buy_in"]
        self.game_id = f"GM-{secrets.randbelow(89999) + 10000}"
        self.history_seq = hand_counter

        self.deck, self.rng_seed, self.rng_commit_hash = create_provably_fair_deck()
        self.community_cards = self.deck[:5]
        deck_idx = 5

        # Build 4-seat table: fill empty seats with AI bots so solo demo works smoothly
        seats_data: List[Dict[str, Any]] = []
        for hp in human_players[:4]:
            live_player = get_player_by_id(hp["player_id"])
            chips = live_player["chips"] if live_player else hp["chips"]
            stack = max(self.big_blind * 2, min(chips, self.buy_in))
            seats_data.append({
                "id": hp["player_id"],
                "name": hp["username"],
                "is_bot": False,
                "stack": stack,
                "initial_stack": stack,
                "invested": 0,
                "street_bet": 0,
                "hole": self.deck[deck_idx:deck_idx + 2],
                "folded": False,
                "allin": False,
                "acted_this_street": False,
                "status": "等待行動",
                "vpip": 0,
                "pfr": 0,
                "cbet_opp": 0,
                "cbet": 0,
                "steal_opp": 0,
                "steal": 0,
                "faced_river_raise": 0,
                "folded_river_raise": 0,
                "win_amount": 0,
                "hand_name": "",
            })
            deck_idx += 2

        bot_idx = 0
        while len(seats_data) < 4:
            bp = BOT_PROFILES[bot_idx % len(BOT_PROFILES)]
            bot_idx += 1
            bot_stack = max(self.buy_in, bp["stack"])
            seats_data.append({
                "id": bp["id"],
                "name": bp["name"],
                "is_bot": True,
                "stack": bot_stack,
                "initial_stack": bot_stack,
                "invested": 0,
                "street_bet": 0,
                "hole": self.deck[deck_idx:deck_idx + 2],
                "folded": False,
                "allin": False,
                "acted_this_street": False,
                "status": "等待行動",
                "vpip": 0,
                "pfr": 0,
                "cbet_opp": 0,
                "cbet": 0,
                "steal_opp": 0,
                "steal": 0,
                "faced_river_raise": 0,
                "folded_river_raise": 0,
                "win_amount": 0,
                "hand_name": "",
            })
            deck_idx += 2

        # Assign positions based on hand counter rotation
        n = len(seats_data)
        pos_names = ["BTN", "SB", "BB", "UTG"][:n]
        offset = hand_counter % n
        for i, seat in enumerate(seats_data):
            seat["seat_index"] = i
            seat["position"] = pos_names[(i + offset) % n]

        self.seats = seats_data
        self.street = "preflop"
        self.revealed = 0
        self.pot = 0
        self.current_bet = self.big_blind
        self.min_raise = self.big_blind
        self.preflop_raiser_id: Optional[str] = None
        self.status = "playing"  # playing | finished
        self.winner_names: List[str] = []
        self.win_hand_name = ""
        self.log: Dict[str, List[str]] = {"preflop": [], "flop": [], "turn": [], "river": []}
        self.events: List[Dict[str, Any]] = []
        self.history_ids: Dict[str, str] = {}

        # Post blinds
        sb_seat = next((s for s in self.seats if s["position"] == "SB"), self.seats[0])
        bb_seat = next((s for s in self.seats if s["position"] == "BB"), self.seats[1 % n])
        self._deduct(sb_seat, self.small_blind)
        sb_seat["status"] = f"小盲 ${self.small_blind}"
        self._deduct(bb_seat, self.big_blind)
        bb_seat["status"] = f"大盲 ${self.big_blind}"

        self._record_event("preflop", "system", "blinds", self.small_blind + self.big_blind,
                           f"{sb_seat['name']} 下小盲 ${self.small_blind}，{bb_seat['name']} 下大盲 ${self.big_blind}")

        # First to act preflop: UTG (index after BB)
        bb_idx = bb_seat["seat_index"]
        self.current_turn_idx = (bb_idx + 1) % n
        self._update_turn_status()

        # If first actor(s) are bots, let them act until a human's turn
        self._run_bots_until_human()

    def _deduct(self, seat: Dict[str, Any], amount: int) -> int:
        take = max(0, min(seat["stack"], amount))
        seat["stack"] -= take
        seat["invested"] += take
        seat["street_bet"] += take
        self.pot += take
        if seat["stack"] == 0:
            seat["allin"] = True
        return take

    def _record_event(self, street: str, actor: str, action: str, amount: int, text: str) -> None:
        self.log[street].append(text)
        self.events.append({
            "street": street,
            "actor": actor,
            "action": action,
            "amount": amount,
            "pot": self.pot,
            "board_count": self.revealed,
            "text": text,
        })

    def _update_turn_status(self) -> None:
        for i, s in enumerate(self.seats):
            if self.status == "finished":
                continue
            if i == self.current_turn_idx and not s["folded"] and not s["allin"]:
                s["status"] = "輪到行動"

    def _active_non_folded(self) -> List[Dict[str, Any]]:
        return [s for s in self.seats if not s["folded"]]

    def _active_can_act(self) -> List[Dict[str, Any]]:
        return [s for s in self.seats if not s["folded"] and not s["allin"]]

    def _round_complete(self) -> bool:
        can_act = self._active_can_act()
        if not can_act:
            return True
        for s in can_act:
            if not s["acted_this_street"]:
                return False
            if s["street_bet"] < self.current_bet:
                return False
        return True

    def _advance_turn_pointer(self) -> None:
        n = len(self.seats)
        for step in range(1, n + 1):
            idx = (self.current_turn_idx + step) % n
            s = self.seats[idx]
            if not s["folded"] and not s["allin"]:
                self.current_turn_idx = idx
                self._update_turn_status()
                return

    def _advance_street(self) -> None:
        for s in self.seats:
            s["street_bet"] = 0
            s["acted_this_street"] = False
            if not s["folded"] and not s["allin"]:
                s["status"] = "等待行動"

        self.current_bet = 0
        self.min_raise = self.big_blind

        if self.street == "preflop":
            self.street = "flop"
            self.revealed = 3
            cards_txt = " ".join(card_str(c) for c in self.community_cards[:3])
            self._record_event("flop", "system", "deal", 0, f"發出翻牌 {cards_txt}")
        elif self.street == "flop":
            self.street = "turn"
            self.revealed = 4
            self._record_event("turn", "system", "deal", 0, f"發出轉牌 {card_str(self.community_cards[3])}")
        elif self.street == "turn":
            self.street = "river"
            self.revealed = 5
            self._record_event("river", "system", "deal", 0, f"發出河牌 {card_str(self.community_cards[4])}")
        elif self.street == "river":
            self.do_showdown()
            return

        # If fewer than 2 players can act (all-in situation), fast-forward to showdown
        if len(self._active_can_act()) <= 1:
            self._advance_street()
            return

        # First to act postflop: SB or next active after BTN
        btn_idx = next((s["seat_index"] for s in self.seats if s["position"] == "BTN"), 0)
        self.current_turn_idx = btn_idx
        self._advance_turn_pointer()

    def process_bet(self, player_id: str, action: str, amount: Optional[int] = None) -> Dict[str, Any]:
        """處理玩家下注動作並推進牌局。"""
        if self.status != "playing":
            raise ValueError("本手牌局已結束，請開始下一局")

        seat = self.seats[self.current_turn_idx]
        if seat["id"] != player_id:
            raise ValueError(f"目前輪到 {seat['name']} 行動")

        self._apply_action(seat, action, amount)
        self._post_action_advance()
        self._run_bots_until_human()
        return {"ok": True}

    def _apply_action(self, seat: Dict[str, Any], action: str, amount: Optional[int] = None) -> None:
        to_call = max(0, self.current_bet - seat["street_bet"])
        street = self.street

        # Track strategy flags for C-bet / Steal / River raise
        if street == "flop" and self.preflop_raiser_id == seat["id"] and self.current_bet == 0:
            seat["cbet_opp"] = 1
        if street == "preflop" and seat["position"] in ("CO", "BTN", "SB") and self.current_bet == self.big_blind:
            seat["steal_opp"] = 1
        if street == "river" and to_call > 0:
            seat["faced_river_raise"] = 1

        if action == "fold":
            seat["folded"] = True
            seat["acted_this_street"] = True
            seat["status"] = "棄牌"
            if street == "river" and to_call > 0:
                seat["folded_river_raise"] = 1
            self._record_event(street, seat["name"], "fold", 0, f"{seat['position']} {seat['name']} Fold")
            return

        if action == "check":
            if to_call > 0:
                # Auto-convert invalid check to call for smoother UX
                action = "call"
            else:
                seat["acted_this_street"] = True
                seat["status"] = "過牌"
                self._record_event(street, seat["name"], "check", 0, f"{seat['name']} Check")
                return

        if action == "call":
            paid = self._deduct(seat, to_call)
            seat["acted_this_street"] = True
            seat["status"] = f"跟注 ${paid}" if paid > 0 else "過牌"
            if street == "preflop" and paid > 0:
                seat["vpip"] = 1
            self._record_event(street, seat["name"], "call", paid, f"{seat['name']} Call ${paid}" if paid > 0 else f"{seat['name']} Check")
            return

        if action == "raise":
            raise_add = amount if (amount and amount > 0) else max(self.min_raise, self.big_blind * 2)
            target_bet = self.current_bet + raise_add
            needed = max(0, target_bet - seat["street_bet"])
            paid = self._deduct(seat, needed)
            if seat["street_bet"] > self.current_bet:
                self.min_raise = max(self.big_blind, seat["street_bet"] - self.current_bet)
                self.current_bet = seat["street_bet"]
                # Reset acted flag for others who need to respond
                for other in self.seats:
                    if other["id"] != seat["id"] and not other["folded"] and not other["allin"]:
                        other["acted_this_street"] = False
            seat["acted_this_street"] = True
            seat["status"] = f"加註至 ${seat['street_bet']}"
            if street == "preflop":
                seat["vpip"] = 1
                seat["pfr"] = 1
                self.preflop_raiser_id = seat["id"]
                if seat["steal_opp"]:
                    seat["steal"] = 1
            if street == "flop" and seat["cbet_opp"]:
                seat["cbet"] = 1
            self._record_event(street, seat["name"], "raise", paid, f"{seat['name']} Raise 至 ${seat['street_bet']}")
            return

        if action == "allin":
            paid = self._deduct(seat, seat["stack"])
            if seat["street_bet"] > self.current_bet:
                self.current_bet = seat["street_bet"]
                for other in self.seats:
                    if other["id"] != seat["id"] and not other["folded"] and not other["allin"]:
                        other["acted_this_street"] = False
            seat["acted_this_street"] = True
            seat["status"] = f"All-in ${seat['street_bet']}"
            if street == "preflop":
                seat["vpip"] = 1
                seat["pfr"] = 1
                self.preflop_raiser_id = seat["id"]
            self._record_event(street, seat["name"], "allin", paid, f"{seat['name']} All-in ${paid}")

    def _post_action_advance(self) -> None:
        contenders = self._active_non_folded()
        if len(contenders) == 1:
            self._settle_single_winner(contenders[0])
            return
        if self._round_complete():
            self._advance_street()
        else:
            self._advance_turn_pointer()

    def _bot_decide(self, seat: Dict[str, Any]) -> Tuple[str, Optional[int]]:
        to_call = max(0, self.current_bet - seat["street_bet"])
        r1 = RANK_VAL[seat["hole"][0]["r"]]
        r2 = RANK_VAL[seat["hole"][1]["r"]]
        is_pair = r1 == r2
        suited = seat["hole"][0]["s"] == seat["hole"][1]["s"]
        high_card = max(r1, r2)
        strength = (r1 + r2) / 28.0 + (0.22 if is_pair else 0.0) + (0.06 if suited else 0.0)

        if self.revealed >= 3:
            score, _ = evaluate_7(seat["hole"] + self.community_cards[:self.revealed])
            tier = score[0]
            strength = min(1.0, 0.35 + tier * 0.14)

        noise = (secrets.randbelow(100) - 50) / 300.0
        eff = strength + noise

        if to_call == 0:
            if eff > 0.72 and seat["stack"] > self.big_blind * 2:
                return "raise", self.big_blind * 2
            return "check", None

        pot_odds = to_call / max(1, self.pot + to_call)
        if eff > 0.85 and seat["stack"] > to_call + self.big_blind * 2:
            return "raise", self.big_blind * 2
        if eff >= pot_odds + 0.25 or to_call <= self.big_blind:
            return "call", None
        if high_card >= 12 and secrets.randbelow(100) < 40:
            return "call", None
        return "fold", None

    def _run_bots_until_human(self) -> None:
        safety = 0
        while self.status == "playing" and safety < 32:
            safety += 1
            seat = self.seats[self.current_turn_idx]
            if not seat["is_bot"] or seat["folded"] or seat["allin"]:
                break
            act, amt = self._bot_decide(seat)
            self._apply_action(seat, act, amt)
            self._post_action_advance()

    def _settle_single_winner(self, winner: Dict[str, Any]) -> None:
        self.status = "finished"
        self.street = "showdown"
        winner["stack"] += self.pot
        winner["win_amount"] = self.pot
        winner["status"] = "贏得底池"
        self.winner_names = [winner["name"]]
        self.win_hand_name = "對手全數棄牌"
        self._record_event(
            "river" if self.revealed >= 5 else self.street if self.street in self.log else "preflop",
            winner["name"], "win", self.pot,
            f"{winner['name']} 收走底池 ${self.pot}（其餘玩家棄牌）"
        )
        self._persist_hand(saw_showdown=False, winner_ids={winner["id"]})

    def do_showdown(self) -> None:
        self.status = "finished"
        self.street = "showdown"
        self.revealed = 5

        contenders = self._active_non_folded()
        best_score: Tuple[int, ...] = (-1,)
        winners: List[Dict[str, Any]] = []
        best_name = ""

        for s in contenders:
            score, name = evaluate_7(s["hole"] + self.community_cards)
            s["hand_name"] = name
            if score > best_score:
                best_score = score
                best_name = name
                winners = [s]
            elif score == best_score:
                winners.append(s)

        share = self.pot // len(winners)
        remainder = self.pot % len(winners)
        for idx, w in enumerate(winners):
            gain = share + (remainder if idx == 0 else 0)
            w["stack"] += gain
            w["win_amount"] = gain
            w["status"] = f"勝出 · {w['hand_name']}"

        for s in contenders:
            if s not in winners:
                s["status"] = s["hand_name"]

        self.winner_names = [w["name"] for w in winners]
        self.win_hand_name = best_name
        win_txt = "、".join(self.winner_names)
        self._record_event("river", win_txt, "showdown", self.pot,
                           f"攤牌：{win_txt} 以「{best_name}」贏得底池 ${self.pot}")
        self._persist_hand(saw_showdown=True, winner_ids={w["id"] for w in winners})

    def _persist_hand(self, saw_showdown: bool, winner_ids: set) -> None:
        for s in self.seats:
            if s["is_bot"]:
                continue
            net = s["win_amount"] - s["invested"]
            # Update real SQLite bankroll
            try:
                adjust_player_chips(s["id"], net, f"牌局 {self.game_id} ({self.room_name}) 結算")
            except Exception:
                pass

            hid = f"HH-{secrets.randbelow(89999) + 10000}"
            self.history_ids[s["id"]] = hid
            clean_log = {
                k: (v if v else ["—"]) for k, v in self.log.items()
            }
            save_hand_history({
                "history_id": hid,
                "game_id": self.game_id,
                "room_id": self.room_id,
                "room_name": self.room_name,
                "blinds": self.blinds_str,
                "big_blind": self.big_blind,
                "player_id": s["id"],
                "position": s["position"],
                "hole_cards": s["hole"],
                "community_cards": self.community_cards,
                "actions_log": clean_log,
                "events": self.events,
                "winner_name": "、".join(self.winner_names),
                "win_hand_name": self.win_hand_name,
                "pot": self.pot,
                "hero_invested": s["invested"],
                "net_result": net,
                "vpip": s["vpip"],
                "pfr": s["pfr"],
                "cbet_opp": s["cbet_opp"],
                "cbet": s["cbet"],
                "steal_opp": s["steal_opp"],
                "steal": s["steal"],
                "saw_showdown": 1 if (saw_showdown and not s["folded"]) else 0,
                "won_showdown": 1 if (saw_showdown and s["id"] in winner_ids) else 0,
                "faced_river_raise": s["faced_river_raise"],
                "folded_river_raise": s["folded_river_raise"],
                "rng_seed": self.rng_seed,
                "rng_commit_hash": self.rng_commit_hash,
            })

    def to_public_state(self, viewer_id: str) -> Dict[str, Any]:
        is_finished = self.status == "finished"
        seats_out = []
        for s in self.seats:
            show_cards = (s["id"] == viewer_id) or (is_finished and not s["folded"] and self.win_hand_name != "對手全數棄牌")
            seats_out.append({
                "id": s["id"],
                "name": s["name"],
                "is_bot": s["is_bot"],
                "position": s["position"],
                "stack": s["stack"],
                "street_bet": s["street_bet"],
                "invested": s["invested"],
                "folded": s["folded"],
                "allin": s["allin"],
                "status": s["status"],
                "is_turn": (self.status == "playing" and s["seat_index"] == self.current_turn_idx),
                "is_winner": s["name"] in self.winner_names,
                "win_amount": s["win_amount"],
                "hand_name": s["hand_name"],
                "hole": s["hole"] if show_cards else None,
            })

        viewer_seat = next((s for s in self.seats if s["id"] == viewer_id), None)
        to_call = max(0, self.current_bet - viewer_seat["street_bet"]) if viewer_seat else 0
        is_my_turn = (
            self.status == "playing"
            and viewer_seat is not None
            and viewer_seat["seat_index"] == self.current_turn_idx
        )

        return {
            "game_id": self.game_id,
            "room_id": self.room_id,
            "room_name": self.room_name,
            "blinds": self.blinds_str,
            "small_blind": self.small_blind,
            "big_blind": self.big_blind,
            "street": self.street,
            "status": self.status,
            "pot": self.pot,
            "current_bet": self.current_bet,
            "min_raise": self.min_raise,
            "to_call": to_call,
            "is_my_turn": is_my_turn,
            "revealed": self.revealed,
            "community_cards": [
                self.community_cards[i] if i < self.revealed else None for i in range(5)
            ],
            "seats": seats_out,
            "winner_names": self.winner_names,
            "win_hand_name": self.win_hand_name,
            "log": self.log,
            "rng_commit_hash": self.rng_commit_hash,
            "rng_seed": self.rng_seed if is_finished else None,
            "history_id": self.history_ids.get(viewer_id),
        }


class RoomManager:
    """對應 team-hw4 UML 類別：Room（管理在線房間、成員與進行中牌局）"""

    def __init__(self) -> None:
        self.members: Dict[str, Dict[str, Dict[str, Any]]] = {}  # room_id -> {player_id: player_dict}
        self.games: Dict[str, PokerGame] = {}
        self.hand_counters: Dict[str, int] = {}

    def join_room(self, room_id: str, player: Dict[str, Any]) -> None:
        self.members.setdefault(room_id, {})
        self.members[room_id][player["player_id"]] = player

    def leave_room(self, room_id: str, player_id: str) -> None:
        if room_id in self.members:
            self.members[room_id].pop(player_id, None)

    def member_count(self, room_id: str) -> int:
        return len(self.members.get(room_id, {}))

    def list_member_names(self, room_id: str) -> List[str]:
        return [p["username"] for p in self.members.get(room_id, {}).values()]

    def start_hand(self, room_meta: Dict[str, Any], requester: Dict[str, Any]) -> PokerGame:
        room_id = room_meta["room_id"]
        self.join_room(room_id, requester)
        players = list(self.members[room_id].values())
        cnt = self.hand_counters.get(room_id, 0) + 1
        self.hand_counters[room_id] = cnt
        game = PokerGame(room_meta, players, cnt)
        self.games[room_id] = game
        return game

    def get_game(self, room_id: str) -> Optional[PokerGame]:
        return self.games.get(room_id)

    def delete_room(self, room_id: str) -> None:
        self.members.pop(room_id, None)
        self.games.pop(room_id, None)
        self.hand_counters.pop(room_id, None)
