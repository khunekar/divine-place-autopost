"""Answers new comments: store link for buyers, a matching random reply for god names."""
import hashlib, hmac, json, os, random, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from classify import GODS, NAME, classify, tidy, words

SAY = json.loads((Path(__file__).parent / "buyer_replies.json").read_text("utf-8"))
PAUSE = float(os.environ.get("REPLY_PAUSE", "4"))
NO_ACCESS = {3, 10, 200}
SLOW_DOWN = {4, 17, 32, 368, 613}


def secret_id(*parts):
    """The data page is public, so commenters are stored only as unreadable codes."""
    return hmac.new(os.environ["TOKEN_KEY"].encode(), "|".join(parts).encode(), hashlib.sha256).hexdigest()[:16]


def pick(s, box, options):
    """Random, but never one of the recently used half."""
    recent = s.setdefault("recent", {}).setdefault(box, [])
    free = [i for i in range(len(options)) if i not in recent]
    i = random.choice(free)
    s["recent"][box] = (recent + [i])[-(len(options) // 2):]
    return options[i]


def when(t):
    return datetime.strptime(t, "%Y-%m-%dT%H:%M:%S%z")


def new_comments(s, ig, ig_id):
    me = ig("GET", "me", fields="username")["username"].lower()
    since = max(datetime.fromisoformat(s["replies_since"]), datetime.now(timezone.utc) - timedelta(days=6))
    seen, out = set(s["seen"]), []
    for post in ig("GET", f"{ig_id}/media", fields="id,caption,permalink,comments_count", limit=25).get("data", []):
        n = post.get("comments_count", 0)
        if s["counts"].get(post["id"]) == n:
            continue
        caption = post.get("caption", "")
        god = next((NAME[w] for w in words(tidy(caption)) if w in NAME), None)
        p = dict(fields="id,text,timestamp,username", limit=50)
        total = 0
        for _ in range(6):
            page = ig("GET", f"{post['id']}/comments", **p)
            rows = page.get("data", [])
            total += len(rows)
            for c in rows:
                c["key"] = secret_id("c", c["id"])
                if c["key"] in seen or when(c["timestamp"]) < since or c.get("username", "").lower() == me:
                    continue
                c.update(post=post["id"], link=post.get("permalink", ""), god=god)
                out.append(c)
            after = page.get("paging", {}).get("cursors", {}).get("after")
            if not rows or not after or not page["paging"].get("next"):
                break
            p["after"] = after
        if n == 0 or total:  # an empty list for a post with comments is looked at again
            s["counts"][post["id"]] = n
    s["counts"] = dict(list(s["counts"].items())[-60:])
    return out


def send_link(s, c, ig, ig_id, cfg, IGError, say):
    """DM first. Returns the public reply that is true for what happened."""
    off = s.get("dm_off_until")
    if not off or datetime.now(timezone.utc) >= datetime.fromisoformat(off):
        body = pick(s, "dm", SAY["dm"]).replace("{link}", cfg["store_link"])
        try:
            ig("POST", f"{ig_id}/messages", recipient=json.dumps({"comment_id": c["id"]}), message=json.dumps({"text": body}))
            return pick(s, "sent", SAY["sent"])
        except IGError as e:
            if e.code in SLOW_DOWN:
                raise
            if e.code in NO_ACCESS:
                s["dm_off_until"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
                if not s.get("dm_told"):
                    s["dm_told"] = True
                    say("ℹ️ Instagram does not allow DMs to everyone yet, so buyers get the \"link in bio\" reply. "
                        "Please make sure your store link is in your bio. I will try DMs again once a day.")
    return pick(s, "bio", SAY["bio"])


def cloud(path, data):
    """Talks to the instant-reply robot on Cloudflare. None = not set up or no answer."""
    url = os.environ.get("WORKER_URL")
    if not url:
        return None
    try:
        r = requests.post(url + path, json=data, timeout=30, headers={"Authorization": "Bearer " + os.environ["ROBOT_KEY"]})
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def sync(s, ig, ig_id, token, IGError, say):
    """Gives Cloudflare the newest key and on/off choice, and brings back its messages for the owner."""
    if not os.environ.get("WORKER_URL"):
        return
    try:
        me = ig("GET", "me", fields="id,username")
    except IGError as e:
        return print("instant replies: not updated, Instagram code", e.code)
    r = cloud("/sync", {"token": token, "on": s["replies"], "since": s["replies_since"], "tg": os.environ["TG_TOKEN"], "owner": os.environ["TG_OWNER"], "name": me["username"].lower(),
                        "ids": [str(ig_id), str(me.get("id", ig_id))]})
    now = datetime.now(timezone.utc)
    if r is None:
        s.setdefault("cloud_down", now.isoformat())
        if now - datetime.fromisoformat(s["cloud_down"]) > timedelta(hours=6) and not s.get("cloud_told"):
            s["cloud_told"] = True
            say("ℹ️ Instant replies (Cloudflare) have not answered for 6 hours. Comments are still answered from here, only slower. Running the setup command again usually repairs it.")
        return print("instant replies: no answer from Cloudflare")
    s.pop("cloud_down", None)
    s.pop("cloud_told", None)
    s["timer"] = bool((r.get("wake") or {}).get("ok"))
    if r["last"]:
        s["cloud_last"] = datetime.fromtimestamp(r["last"] / 1000, timezone.utc).isoformat(timespec="minutes")
    if r["alerts"]:
        say("💬 From your instant replies:\n\n" + "\n\n".join(r["alerts"]))
    if r["buy"]:
        say(f"🛍 {r['buy']} buyer(s) answered instantly with your store link.")
    if r["stopped"]:
        s["replies"] = False
    print("instant replies:", {k: r[k] for k in ("buy", "god", "lost", "waiting")}, "last comment received:", s.get("cloud_last", "never"))


def cloud_status(s):
    if not os.environ.get("WORKER_URL"):
        return "not set up"
    if s.get("cloud_down"):
        return "no answer right now, so replies come from here"
    if not s.get("cloud_last"):
        return "ready, but Instagram has not sent any comment yet"
    minutes = int((datetime.now(timezone.utc) - datetime.fromisoformat(s["cloud_last"])).total_seconds() // 60)
    ago = f"{minutes} minutes" if minutes < 120 else f"{minutes // 60} hours" if minutes < 2880 else f"{minutes // 1440} days"
    return f"working, last comment came {ago} ago"


def timer_status(s):
    return "working, every 5 minutes" if s.get("timer") else "not set up, posts can be late"


def have_replied(ig, c, me, IGError):
    try:
        return any(r.get("username", "").lower() == me for r in ig("GET", f"{c['id']}/replies", fields="username", limit=50).get("data", []))
    except IGError:
        return True


def answer(s, ig, ig_id, cfg, IGError, save, say):
    if not s["replies"]:
        return
    try:
        found = new_comments(s, ig, ig_id)
    except IGError as e:
        s["counts"] = {}
        if e.code in NO_ACCESS:
            s["replies"] = False
            say("⚠️ Comment replies are OFF: the Instagram key has no comment permission. Make a new key with comments and messages allowed, then run the setup command again.")
        else:
            say(f"⚠️ Could not read comments this time: {e}")
        return
    todo, tell, done = [], [], set(s["people"])
    for c in found:
        kind, extra = classify(c.get("text", ""), c["god"])
        c["kind"], c["extra"] = kind, extra
        if kind == "owner":
            tell.append(c)
            continue
        if kind in ("buy", "god"):
            c["who"] = secret_id("p", c.get("username", c["id"]), c["post"], kind)
            if c["who"] not in done:
                done.add(c["who"])
                todo.append((0 if kind == "buy" else 1, c["timestamp"], kind, extra, c))
                continue
        s["seen"].append(c["key"])
    todo.sort(key=lambda x: x[:2])
    limit = cfg["replies_per_check"]
    asked = [dict(id=c["id"], kind=c["kind"], who=f"{c.get('username', '').lower() or c['id']}|{c['post']}|{c['kind']}")
             for c in tell + [x[-1] for x in todo]]
    r = cloud("/claim", {"list": asked, "limit": limit}) if asked else None
    if r:                          # Cloudflare already took care of the "no" ones
        yes, no = set(r["yes"]), set(r["no"])
        for c in tell + [x[-1] for x in todo]:
            if c["id"] in no:
                s["seen"].append(c["key"])
                if "who" in c:
                    s["people"].append(c["who"])
        tell = [c for c in tell if c["id"] in yes]
        later = [x for x in todo if x[-1]["id"] not in yes | no]
        todo = [x for x in todo if x[-1]["id"] in yes]
    else:
        later, todo = todo[limit:], todo[:limit]
        if os.environ.get("WORKER_URL"):   # it may have answered before it stopped responding
            me = ig("GET", "me", fields="username")["username"].lower()
            for x in [x for x in todo if have_replied(ig, x[-1], me, IGError)]:
                s["seen"].append(x[-1]["key"])
                todo.remove(x)
    s["seen"] += [c["key"] for c in tell]
    tell += [x[-1] for x in todo if x[2] == "buy" and x[3]]
    for *_, c in later:            # look at these posts again next time
        s["counts"].pop(c["post"], None)
    # Remembered before sending, so a sudden stop can never answer someone twice.
    for *_, c in todo:
        s["seen"].append(c["key"])
        s["people"].append(c["who"])
    s["seen"], s["people"] = s["seen"][-6000:], s["people"][-6000:]
    save(s)
    sent = {"buy": 0, "god": 0}
    for n, (_, _, kind, extra, c) in enumerate(todo):
        try:
            text = send_link(s, c, ig, ig_id, cfg, IGError, say) if kind == "buy" else pick(s, extra, GODS[extra]["replies"])
            ig("POST", f"{c['id']}/replies", message=text)
            sent[kind] += 1
        except IGError as e:
            if e.code in NO_ACCESS or e.code == 368:
                s["replies"] = False
                say(f"⚠️ Comment replies are now OFF because Instagram refused: {e}")
            if e.code in NO_ACCESS or e.code in SLOW_DOWN:
                for *_, x in todo[n + 1:]:
                    s["seen"].remove(x["key"])
                    s["people"].remove(x["who"])
                    s["counts"].pop(x["post"], None)
                left = {x["id"] for *_, x in todo[n + 1:]}
                cloud("/release", {"list": [a for a in asked if a["id"] in left]})
                break
            print("one reply was not sent, code", e.code)
        time.sleep(PAUSE * random.uniform(0.7, 1.5))
    if tell:
        lines = [f"@{c.get('username', '?')}: {c.get('text', '')[:150]}\n{c['link']}" for c in tell[:10]]
        more = f"\n\n...and {len(tell) - 10} more" if len(tell) > 10 else ""
        say("💬 These comments need you:\n\n" + "\n\n".join(lines) + more)
    if sent["buy"]:
        say(f"🛍 {sent['buy']} buyer(s) answered with your store link.")
    print("replies:", sent, "waiting:", len(later))
