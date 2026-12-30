#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LOOT JUNCTION | Naturals Rewards Santa Bot
(built for rewards.naturalicecreams.in - Naturals Ice Cream)
--------------------------------------------------------
API overview:

  Backend : https://api.famepilot.com/loyalty/public/
  Headers : X-Loyalty-Domain: rewards.naturalicecreams.in
            Authorization: Bearer <token>     (after login)
            X-Device-Id:   <uuid>             (after login)

  Flow:
    1) Login  POST otp/      {phone}                         → WhatsApp 4-digit OTP
             POST verify/   {phone, otp, consent:true}      → {token}
    2) Home   GET  home/                                     → points / plays / quiz / draws
    3) Santa Catch mini-game (30 sec, catch ice cream scoops, score >=100 enters draw)
             POST games/santa-catch/start/                  → {session, seconds, config}
              wait for the round to end (30s)
             POST games/santa-catch/play/  {score, scoops, golds, coal_hits,
                                            serves, top_streak, misses,
                                            session, device_id}
    4) Spin / scratch cards  POST games/plays/{token_id}/play/
    5) Quiz  POST quiz/  {quiz_id, answers}

Scoring rules (extracted from the site's JS, matches the frontend exactly):
    scoop=1  gold=2  coal=-1.5  serve=10   combo_step=4  max_multiplier=5
    combo +1 per caught item, multiplier = min(1 + combo // 4, 5)
    stacking 4 scoops → serve: +10 points
    missing or catching coal → combo resets to zero

Usage:
    python3 naturals_santa.py login --phone 9876543210
    python3 naturals_santa.py status
    python3 naturals_santa.py santa --target 170
    python3 naturals_santa.py spins
    python3 naturals_santa.py all
"""

import argparse
import json
import os
import random
import sys
import time
import uuid

import requests

BASE = "https://api.famepilot.com/loyalty/public/"
DOMAIN = "rewards.naturalicecreams.in"
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".naturals_state.json")

TIMEOUT = 20

DEFAULT_CFG = {
    "points": {"scoop": 1, "gold": 2, "coal": -1.5, "serve": 10},
    "combo_step": 4,
    "max_multiplier": 5,
    "max_stack": 4,
    "coal_floors_at_zero": True,
    "spawn": {"coal_chance": 0.15, "coal_from_s": 3, "gold_chance": 0.1, "gold_from_s": 5},
}

# Score bounds — every submitted round must land inside [MIN, MAX].
# MIN = 100 → minimum to earn the 100-point reward
# MAX = 200 → "humanly possible" cap; above this is not realistic gameplay
MIN_REWARD_SCORE = 100.0
MAX_HUMAN_SCORE = 200.0

BRAND = "LOOT JUNCTION"
BANNER = (
    "============================================\n"
    "  LOOT JUNCTION | Naturals Rewards Bot\n"
    "  Santa Catch - Ice Cream Collection\n"
    "  WhatsApp Login + Auto Gameplay\n"
    "============================================"
)


# ─────────────────────────── State File ───────────────────────────

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_state(st):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


# ─────────────────────────── HTTP ───────────────────────────

class ApiError(Exception):
    def __init__(self, code, message, status=0):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def call(path, method="GET", body=None, auth=False, state=None, retries=3):
    headers = {
        "Content-Type": "application/json",
        "X-Loyalty-Domain": DOMAIN,
        "Accept": "application/json",
        "Accept-Language": "en-IN,en;q=0.9",
        "Origin": "https://rewards.naturalicecreams.in",
        "Referer": "https://rewards.naturalicecreams.in/",
        "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    }
    if auth:
        if not state or not state.get("token"):
            raise ApiError("no_token", "Please login first to get a token")
        headers["Authorization"] = "Bearer " + state["token"]
        headers["X-Device-Id"] = state.get("device_id") or ensure_device(state)

    url = BASE + path.lstrip("/")
    last = None
    for attempt in range(retries):
        try:
            r = requests.request(method, url, headers=headers,
                                 json=body if body is not None else None,
                                 timeout=TIMEOUT)
        except requests.RequestException as e:
            last = ApiError("network", str(e), 0)
            time.sleep(1.2 * (attempt + 1))
            continue

        if r.status_code == 429:
            # Inspect JSON payload first so terminal business errors (e.g. no_plays_left)
            # returned with HTTP 429 are raised immediately instead of retried.
            try:
                payload = r.json()
            except Exception:
                payload = None
            if isinstance(payload, dict) and payload.get("success") is False:
                bcode = payload.get("code") or "error"
                if bcode not in ("rate_limited", "too_many_requests"):
                    raise ApiError(bcode, payload.get("message") or "unknown error", r.status_code)
            wait = float(r.headers.get("Retry-After") or 0) or (1.5 * (attempt + 1))
            sys.stderr.write("  [!] Rate limited (429), retrying in %.1fs\n" % wait)
            time.sleep(wait)
            last = ApiError("rate_limited", "429", 429)
            continue

        try:
            data = r.json()
        except Exception:
            if r.status_code >= 500 and attempt < retries - 1:
                time.sleep(1.2 * (attempt + 1))
                last = ApiError("server", "HTTP %d" % r.status_code, r.status_code)
                continue
            raise ApiError("bad_response", "HTTP %d: %s" % (r.status_code, r.text[:200]), r.status_code)

        if not data.get("success"):
            code = data.get("code") or "error"
            msg = data.get("message") or "unknown error"
            if code == "token_invalid":
                state and state.pop("token", None)
                save_state(state)
            raise ApiError(code, msg, r.status_code)
        return data.get("data")

    raise last or ApiError("unknown", "request failed")


def ensure_device(state):
    if not state.get("device_id"):
        state["device_id"] = (state.get("device_id") or str(uuid.uuid4()))
        save_state(state)
    return state["device_id"]


# ─────────────────────────── Commands ───────────────────────────

def cmd_login(args):
    state = load_state()
    phone = "".join(ch for ch in args.phone if ch.isdigit())
    if phone.startswith("91") and len(phone) == 12:
        phone = phone[2:]
    if len(phone) != 10:
        print("Phone number must be a 10-digit Indian number, e.g. 9876543210")
        return 1

    ensure_device(state)
    print("[1/2] Requesting WhatsApp OTP for %s ..." % phone)
    call("otp/", "POST", {"phone": phone}, state=state)
    print("      OTP sent to WhatsApp (4-digit code)")

    otp = args.otp or input("Enter the 4-digit OTP received on WhatsApp: ").strip()
    otp = "".join(ch for ch in otp if ch.isdigit())
    if len(otp) != 4:
        print("OTP must be 4 digits")
        return 1

    d = call("verify/", "POST", {"phone": phone, "otp": otp, "consent": True}, state=state)
    token = d.get("token") if isinstance(d, dict) else None
    if not token:
        print("No token in login response:", d)
        return 1

    state.update({"token": token, "phone": phone, "saved_at": int(time.time())})
    save_state(state)
    print("[2/2] Login successful, token saved to .naturals_state.json")
    return 0


def cmd_status(args):
    state = load_state()
    d = call("home/", auth=True, state=state)
    pts = (d.get("points") or {}).get("balance")
    member = d.get("member") or {}
    sc = d.get("santa_catch") or {}
    print("Account    : %s  (+%s)" % (member.get("name") or "-", member.get("phone") or state.get("phone") or "?"))
    print("Points     : %s" % pts)
    print("--- Santa Catch ---")
    print("  Enabled      : %s" % sc.get("enabled"))
    print("  Played today : %s" % sc.get("played_today"))
    print("  Plays left   : %s" % sc.get("plays_left"))
    print("  My best score: %s" % sc.get("my_best_score"))
    print("  Top score    : %s" % sc.get("top_score"))
    print("  Points/reward: %s" % sc.get("points"))
    print("  Draw threshold: %s" % sc.get("min_required_points"))
    pr = d.get("plays_ready") or []
    print("--- Pending spins/scratch cards: %d ---" % len(pr))
    for p in pr:
        print("   id=%s  game=%s  name=%s" % (p.get("token_id") or p.get("id"), p.get("game") or p.get("type"), p.get("name")))
    quiz = d.get("quiz") or {}
    print("--- Quiz: %s ---" % (("yes (%d questions)" % len(quiz.get("questions") or [])) if quiz.get("questions") else "no"))
    for q in (quiz.get("questions") or []):
        print("   Q:", q.get("text") or q.get("question") or q.get("name"))
        for o in (q.get("options") or q.get("choices") or []):
            if isinstance(o, dict):
                print("      -", o.get("id", o.get("value")), o.get("label") or o.get("text"))
            else:
                print("      -", o)
    ld = d.get("lucky_draws") or []
    print("--- Lucky draws: %d ---" % len(ld))
    for x in ld:
        print("   ", x.get("name") or x.get("title"), "|", {k: x.get(k) for k in ("entries", "my_entries") if k in x})
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=2))
    return 0


# ───────────────────────── Score Simulation ─────────────────────────

def _merge_cfg(remote):
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    if isinstance(remote, dict):
        for k, v in remote.items():
            if k in ("points", "spawn") and isinstance(v, dict):
                cfg[k].update(v)
            elif v is not None:
                cfg[k] = v
    return cfg


def simulate_round(cfg, seconds=30, catch_prob=0.92, seed=None, coal_prob=None):
    """Faithfully mirrors the frontend Santa Catch scoring logic, producing self-consistent stats."""
    rnd = random.Random(seed)
    pts = cfg["points"]
    step = max(1, int(cfg.get("combo_step", 4)))
    max_mult = int(cfg.get("max_multiplier", 5))
    max_stack = int(cfg.get("max_stack", 4))
    sp = cfg.get("spawn", {})
    coal_chance = float(sp.get("coal_chance", 0.15))
    coal_from = float(sp.get("coal_from_s", 3))
    gold_chance = float(sp.get("gold_chance", 0.1))
    gold_from = float(sp.get("gold_from_s", 5))

    def r2(x):
        return round(x * 100) / 100

    t = 0.0
    spawn_t = 0.6
    combo = score = top = 0.0
    scoops = golds = coals = serves = misses = 0
    stack = 0

    while True:
        t += spawn_t
        if t >= seconds:
            break
        e = t / seconds
        spawn_t = (0.85 + (0.36 - 0.85) * e) * (0.8 + rnd.random() * 0.4)

        n = 2 if (t > 10 and rnd.random() < 0.18) else 1
        for _ in range(n):
            r = rnd.random()
            if t > coal_from and r < coal_chance:
                typ = "coal"
            elif t > gold_from and r > 1 - gold_chance:
                typ = "gold"
            else:
                typ = "scoop"

            if typ == "coal":
                if rnd.random() < (catch_prob if coal_prob is None else coal_prob):
                    score = r2(score + pts["coal"])
                    if cfg.get("coal_floors_at_zero", True) and score < 0:
                        score = 0
                    combo = 0
                    coals += 1
                    if stack > 0:
                        stack -= 1
                continue

            if rnd.random() >= catch_prob:
                misses += 1
                combo = 0
                continue

            combo += 1
            mult = min(1 + combo // step, max_mult)
            score = r2(score + pts[typ] * mult)
            top = max(top, combo)
            if typ == "scoop":
                scoops += 1
            else:
                golds += 1
            stack += 1
            if stack >= max_stack:
                serves += 1
                score = r2(score + pts["serve"])
                stack = 0

    return {
        "score": score,
        "scoops": int(scoops),
        "golds": int(golds),
        "coal_hits": int(coals),
        "serves": int(serves),
        "top_streak": int(top),
        "misses": int(misses),
    }


def pick_round(cfg, seconds, target,
               min_score=MIN_REWARD_SCORE,
               max_score=MAX_HUMAN_SCORE,
               tries=6000):
    """Pick a simulated round whose score is inside [min_score, max_score].

    - If target > 0: picks the score closest to target (still clamped to the range).
    - If target <= 0: picks a random score inside the range (natural variety).
    - The fallback sweep varies both catch_prob and coal_prob so the score
      doesn't collapse into a single narrow band.
    """
    best = None
    best_key = None

    # Primary sweep — wide spread of "player skill" profiles
    for _ in range(tries):
        p = random.uniform(0.70, 0.98)          # catch rate for scoops/golds
        cp = random.uniform(0.10, 0.50)         # coal catch rate (lower = dodge more coal)
        s = simulate_round(cfg, seconds=seconds, catch_prob=p, coal_prob=cp,
                           seed=random.randrange(1 << 30))
        sc = s["score"]
        if not (min_score <= sc <= max_score):
            continue
        if target and target > 0:
            key = abs(sc - target)
        else:
            key = random.random()
        if best is None or key < best_key:
            best, best_key = s, key
        if target and target > 0 and key <= 4.0:
            break

    if best is not None:
        return best

    # Fallback 1 — same profile, wider exploration
    for _ in range(8000):
        p = random.uniform(0.60, 0.99)
        cp = random.uniform(0.05, 0.60)
        s = simulate_round(cfg, seconds=seconds, catch_prob=p, coal_prob=cp,
                           seed=random.randrange(1 << 30))
        if min_score <= s["score"] <= max_score:
            return s

    # Fallback 2 — closest possible to the allowed range (extremely rare)
    def _dist(x):
        sc = x["score"]
        if min_score <= sc <= max_score:
            return 0.0
        return min(abs(sc - min_score), abs(sc - max_score))

    cands = [simulate_round(cfg, seconds=seconds,
                            catch_prob=random.uniform(0.60, 0.99),
                            coal_prob=random.uniform(0.05, 0.60),
                            seed=random.randrange(1 << 30))
             for _ in range(1000)]
    return min(cands, key=_dist)


SKIP_PLAY_CODES = ("no_plays_left", "already_played", "draw_closed", "no_open_draw")
AUTH_ERROR_CODES = ("no_token", "token_invalid")


def cmd_santa(args):
    state = load_state()
    min_score = getattr(args, "min_score", MIN_REWARD_SCORE)
    max_score = getattr(args, "max_score", MAX_HUMAN_SCORE)

    for attempt in range(args.attempts):
        print("\n=== Round %d ===" % (attempt + 1))
        print("Start: POST games/santa-catch/start/ ...")
        try:
            d = call("games/santa-catch/start/", "POST", {}, auth=True, state=state)
        except ApiError as e:
            if e.code in AUTH_ERROR_CODES:
                raise
            if e.code in SKIP_PLAY_CODES:
                print("  ! Skipped: [%s] %s" % (e.code, e.message))
                return 2
            print("  ✗ Start failed: [%s] %s" % (e.code, e.message))
            continue

        session = d.get("session")
        seconds = int(d.get("seconds") or 30)
        cfg = _merge_cfg(d.get("config"))
        print("  Got session, %ds, config: %s" % (seconds, json.dumps(cfg, ensure_ascii=False)))

        sim = pick_round(cfg, seconds, args.target,
                         min_score=min_score, max_score=max_score)
        print("  Simulated round: score=%.2f  scoops=%d golds=%d serves=%d coal=%d top_streak=%d misses=%d"
              % (sim["score"], sim["scoops"], sim["golds"], sim["serves"], sim["coal_hits"], sim["top_streak"], sim["misses"]))

        wait = args.wait if args.wait is not None else seconds + 1
        if wait > 0:
            jitter = random.uniform(0.3, 1.5)
            total_wait = wait + jitter
            print("  Waiting %.1fs (%.0fs base + %.1fs jitter) ..." % (total_wait, wait, jitter))
            time.sleep(total_wait)

        payload = dict(sim)
        payload["session"] = session
        payload["device_id"] = ensure_device(state)

        print("Submit score: POST games/santa-catch/play/ ...")
        try:
            res = call("games/santa-catch/play/", "POST", payload, auth=True, state=state)
        except ApiError as e:
            if e.code in AUTH_ERROR_CODES:
                raise
            print("  ✗ Failed: [%s] %s" % (e.code, e.message))
            if e.code in SKIP_PLAY_CODES:
                return 2
            continue

        print("  ✓ Success:")
        print("    " + json.dumps(res, ensure_ascii=False))
        if res.get("points") is not None:
            print("    +%s points" % res.get("points"))
        if res.get("entry_id"):
            print("    +1 draw entry (%s, total %s)" % (res.get("draw"), res.get("entries")))
        if res.get("top_score") is not None:
            print("    Top score: %s" % res.get("top_score"))
        return 0
    return 3


def _play_pending_spins(state):
    d = call("home/", auth=True, state=state)
    pr = d.get("plays_ready") or []
    if not pr:
        print("No pending spins / scratch cards")
        return 0, 0
    played = 0
    errors = 0
    for p in pr:
        pid = p.get("token_id") or p.get("id")
        if not pid:
            continue
        print("Playing %s (%s) ..." % (pid, p.get("name") or p.get("game") or "spin"))
        try:
            res = call("games/plays/%s/play/" % pid, "POST", {}, auth=True, state=state)
            print("   ✓", json.dumps(res, ensure_ascii=False))
            played += 1
        except ApiError as e:
            if e.code in AUTH_ERROR_CODES:
                raise
            print("   ✗ [%s] %s" % (e.code, e.message))
            errors += 1
        time.sleep(1.0)
    return played, 1 if errors else 0


def cmd_spins(args):
    state = load_state()
    _, rc = _play_pending_spins(state)
    return rc


def cmd_quiz(args):
    state = load_state()
    d = call("home/", auth=True, state=state)
    quiz = d.get("quiz") or {}
    qs = quiz.get("questions") or []
    if not qs or not quiz.get("id"):
        print("No quiz available")
        return 0

    answers = {}
    given = json.loads(args.answers) if args.answers else {}
    for q in qs:
        qid = q.get("id")
        opts = q.get("options") or q.get("choices") or []
        if qid in given:
            answers[str(qid)] = given[qid]
            continue
        print("\nQ: %s" % (q.get("text") or q.get("question") or q.get("name")))
        for i, o in enumerate(opts):
            if isinstance(o, dict):
                print("   [%d] %s  (id=%s)" % (i, o.get("label") or o.get("text"), o.get("id", o.get("value"))))
            else:
                print("   [%d] %s" % (i, o))
        sel = input("Choose option number (Enter = first): ").strip()
        idx = int(sel) if sel.isdigit() and int(sel) < len(opts) else 0
        o = opts[idx]
        answers[str(qid)] = o.get("id", o.get("value")) if isinstance(o, dict) else o

    res = call("quiz/", "POST", {"quiz_id": quiz.get("id"), "answers": answers}, auth=True, state=state)
    print("\n✓ Submitted:", json.dumps(res, ensure_ascii=False))
    return 0


def cmd_all(args):
    rc = cmd_status(args)
    print()
    santa_rc = cmd_santa(args)
    print()
    spins_played, spins_rc = _play_pending_spins(load_state())
    if santa_rc == 0 or spins_played > 0:
        try:
            after = call("home/", auth=True, state=load_state())
            print("\nPoints now : %s" % ((after.get("points") or {}).get("balance")))
        except ApiError:
            pass
    # santa_rc == 2 (daily plays exhausted / already played / draw closed) is non-fatal in `all`
    # so pending spins/scratch cards still complete cleanly without marking the run failed.
    if santa_rc == 2:
        santa_rc = 0
    return rc or santa_rc or spins_rc


def main():
    ap = argparse.ArgumentParser(
        description="LOOT JUNCTION - Naturals Rewards automation (WhatsApp OTP login + Santa Catch ice cream collection + spins + quiz)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python3 naturals_santa.py login --phone 9876543210
  python3 naturals_santa.py status
  python3 naturals_santa.py santa --target 160
  python3 naturals_santa.py spins
  python3 naturals_santa.py all --target 160
  python3 naturals_santa.py          # same as status
""",
    )
    sub = ap.add_subparsers(dest="cmd", required=False)

    p = sub.add_parser("login", help="phone login, OTP via WhatsApp")
    p.add_argument("--phone", required=True)
    p.add_argument("--otp", default=None, help="pass OTP non-interactive")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("status", help="points / plays left / quiz / draws")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("santa", help="play Santa Catch and submit score")
    p.add_argument("--target", type=float, default=150, help="target score (>=100 for draw), default 150")
    p.add_argument("--wait", type=float, default=None, help="seconds to wait after start, default=round length+1")
    p.add_argument("--attempts", type=int, default=1)
    p.add_argument("--min-score", type=float, default=MIN_REWARD_SCORE,
                   help="minimum acceptable score (default 100)")
    p.add_argument("--max-score", type=float, default=MAX_HUMAN_SCORE,
                   help="maximum acceptable score (default 200)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_santa)

    p = sub.add_parser("spins", help="play all ready spin/scratch cards")
    p.set_defaults(func=cmd_spins)

    p = sub.add_parser("quiz", help="answer quiz for rewards")
    p.add_argument("--answers", default=None, help='JSON e.g. \'{"123":"opt1"}\'')
    p.set_defaults(func=cmd_quiz)

    p = sub.add_parser("all", help="status + santa + spins")
    p.add_argument("--target", type=float, default=150)
    p.add_argument("--wait", type=float, default=None)
    p.add_argument("--attempts", type=int, default=1)
    p.add_argument("--min-score", type=float, default=MIN_REWARD_SCORE,
                   help="minimum acceptable score (default 100)")
    p.add_argument("--max-score", type=float, default=MAX_HUMAN_SCORE,
                   help="maximum acceptable score (default 200)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_all)

    args = ap.parse_args()
    print(BANNER)
    print()
    if not getattr(args, "func", None):
        # bare run → status if logged in, else show help
        state = load_state()
        if state.get("token"):
            args.func = cmd_status
            args.json = False
        else:
            ap.print_help()
            sys.exit(0)
    try:
        sys.exit(args.func(args) or 0)
    except ApiError as e:
        print("API error: [%s] %s" % (e.code, e.message))
        sys.exit(1)
    except KeyboardInterrupt:
        print("\ninterrupted")
        sys.exit(130)


if __name__ == "__main__":
    main()
