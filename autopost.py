"""Divine Place autopost: Telegram images or video -> 9:16 -> Instagram carousel or reel."""
import hashlib, io, json, os, re, shutil, subprocess, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from cryptography.fernet import Fernet
from PIL import Image, ImageCms, ImageFilter, ImageOps

import comments
from classify import GODS

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", ROOT / "data"))
CFG = json.loads((ROOT / "config.json").read_text("utf-8"))
CAPS = json.loads((ROOT / "captions.json").read_text("utf-8"))
ALIAS = {n: k for k, v in GODS.items() if k in CAPS for n in v["names"]}
ALIAS.update({n.lower(): k for k, v in CAPS.items() for n in v["names"]})
TZ = ZoneInfo(CFG["timezone"])
W, H = 1080, 1920
TG = os.environ.get("TG_BASE", "https://api.telegram.org")
IG = os.environ.get("IG_BASE", "https://graph.instagram.com")
RUP = os.environ.get("RUP_BASE", "https://rupload.facebook.com")
RAW = os.environ.get("RAW_BASE", "https://raw.githubusercontent.com")
POLL = float(os.environ.get("POLL_SECONDS", "10"))
TG_TOKEN, OWNER = os.environ["TG_TOKEN"], int(os.environ["TG_OWNER"])
IG_ID, REPO = os.environ["IG_USER_ID"], os.environ.get("GITHUB_REPOSITORY", "me/repo")
SECRETS = {TG_TOKEN, os.environ["IG_TOKEN"], os.environ["TOKEN_KEY"]} | {os.environ[k] for k in ("ROBOT_KEY", "WORKER_URL") if os.environ.get(k)}


class IGError(Exception):
    def __init__(self, msg, code=None, sub=None):
        super().__init__(msg)
        self.code, self.sub = code, sub


def clean(x):
    """The run log is public, so no key may ever be printed."""
    s = str(x)
    for k in SECRETS:
        s = s.replace(k, "***")
    return s


def now():
    fake = os.environ.get("FAKE_NOW")
    return datetime.fromisoformat(fake).replace(tzinfo=TZ) if fake else datetime.now(TZ)


# ---------- saved data (branch "data", always one commit so it stays small)
def load():
    f = DATA / "state.json"
    s = json.loads(f.read_text("utf-8")) if f.exists() else {}
    for k, v in dict(offset=0, live=False, draft=[], videos=[], queue=[], used=[], next_id=1,
                     mode="photo", refreshed=now().isoformat(), replies=False, replies_since="",
                     seen=[], people=[], counts={}, posted=[]).items():
        s.setdefault(k, v)
    for p in s["queue"]:  # posts saved by an earlier version
        p.setdefault("kind", "carousel")
        p.setdefault("ai", bool(CFG.get("ai_label")))
    return s


def git(*a):
    r = subprocess.run(["git", "-C", str(DATA), *a], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(clean(f"git {a[0]} failed: {r.stderr[-300:]}"))
    return r.stdout.strip()


def save(s):
    (DATA / "state.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), "utf-8")
    git("add", "-A")
    if not git("status", "--porcelain"):
        return git("rev-parse", "HEAD")
    git("-c", "user.name=autopost", "-c", "user.email=autopost@users.noreply.github.com",
        "commit", "-q", "--amend", "--reset-author", "-m", "data")
    git("push", "-q", "--force", "origin", "HEAD:data")
    return git("rev-parse", "HEAD")


# ---------- Telegram
def tg(method, files=None, **p):
    r = requests.post(f"{TG}/bot{TG_TOKEN}/{method}", data=p, files=files, timeout=90)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(clean(f"Telegram {method}: {j.get('description')}"))
    return j["result"]


def say(text):
    try:
        tg("sendMessage", chat_id=OWNER, text=clean(text)[:4000], disable_web_page_preview="true")
    except Exception as e:
        print("Telegram message not sent:", clean(e))


def tg_download(file_id):
    path = tg("getFile", file_id=file_id)["file_path"]
    r = requests.get(f"{TG}/file/bot{TG_TOKEN}/{path}", timeout=120)
    r.raise_for_status()
    return r.content


HELP = ("🙏 How to use\nCarousel: send 2 to 10 images. Reel: send one video.\nThen type the god name, for example: ganesh\n"
        "To use your own caption, write it after the name.\nFor a real (not AI) photo or video, type: ganesh real\n\nOther words you can send:\n"
        "live on - start real posting\nlive off - stop posting\nreplies on - answer comments\nreplies off - stop answering comments\npost now - post the next one now\n"
        "status - see what is waiting\nskip - remove the newest waiting post\ncancel - forget images and videos not finished yet\n\nNames: "
        + ", ".join(CAPS))


# ---------- images
def fit_916(raw):
    """Whole image on 1080x1920. Never crops: other shapes get soft blurred edges."""
    im = Image.open(io.BytesIO(raw))
    icc = im.info.get("icc_profile")
    im = ImageOps.exif_transpose(im)
    if icc and im.mode in ("RGB", "RGBA"):
        try:
            im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                                           ImageCms.createProfile("sRGB"), outputMode=im.mode)
        except Exception:
            pass
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        base = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(base, im)
    im = im.convert("RGB")
    if abs((im.width / im.height) / (W / H) - 1) < 0.01:
        out = im.resize((W, H), Image.LANCZOS)
    else:
        small = ImageOps.fit(im, (W // 4, H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(14))
        out = small.resize((W, H), Image.BICUBIC).point(lambda v: int(v * 0.75))
        k = min(W / im.width, H / im.height)
        fg = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
        out.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    b = io.BytesIO()
    out.save(b, "JPEG", quality=92, subsampling=0)
    return b.getvalue()


def probe(path):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                                  capture_output=True, text=True, check=True).stdout)
    v = next(x for x in j["streams"] if x["codec_type"] == "video" and not x.get("disposition", {}).get("attached_pic"))
    w, h = int(v["width"]), int(v["height"])
    turn = next((abs(int(d["rotation"])) for d in v.get("side_data_list", []) if "rotation" in d), 0)
    if turn % 180 == 90:
        w, h = h, w
    a, _, b = v.get("avg_frame_rate", "30/1").partition("/")
    fps = float(a) / float(b or 1) if float(b or 1) else 30
    return dict(w=w, h=h, sec=float(j["format"].get("duration", 0)), fps=fps,
                sound=any(x["codec_type"] == "audio" for x in j["streams"]))


def video_916(src, dst, i):
    """Whole video on 1080x1920. Never crops: other shapes get soft blurred edges. Sound is kept."""
    fps = 60 if i["fps"] > 45 else 30
    if abs((i["w"] / i["h"]) / (W / H) - 1) < 0.01:
        vf = f"[0:v:0]scale={W}:{H}:flags=lanczos,setsar=1,fps={fps},format=yuv420p[v]"
    else:
        vf = (f"[0:v:0]fps={fps},split[a][b];"
              f"[a]scale={W//4}:{H//4}:force_original_aspect_ratio=increase,crop={W//4}:{H//4},boxblur=12:2,"
              f"scale={W}:{H},eq=brightness=-0.12[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]")
    rate = int(min(8000, 640_000 / max(i["sec"], 1)))  # keeps the file under GitHub's 100 MB limit
    silent = [] if i["sound"] else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), *silent, "-filter_complex", vf, "-map", "[v]",
                    "-map", "0:a:0" if i["sound"] else "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-maxrate", f"{rate}k", "-bufsize", f"{rate * 2}k", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                    "-shortest", "-movflags", "+faststart", str(dst)], check=True, capture_output=True)


def split(items):
    """Groups of at most 10, and never a last group of 1."""
    out = []
    while len(items) > 10:
        n = 9 if len(items) == 11 else 10
        out.append(items[:n])
        items = items[n:]
    return out + [items]


def make_caption(key, own):
    c = CAPS[key]
    return ('❤️ Comment "LINK" below and we\'ll send it straight to your DM! 📩\n\n'
            f"{own or c['text']}\n\n{c['tags']}")[:2200]


# ---------- reading the owner's messages
def add_image(s, m):
    if m.get("photo"):
        f = m["photo"][-1]
    else:
        f = m["document"]
        if f.get("file_size", 0) > 20_000_000:
            return say("That file is over 20 MB, so Telegram won't pass it on. Please send a smaller one.")
    if any(d["uid"] == f["file_unique_id"] for d in s["draft"]):
        return
    try:
        jpg = fit_916(tg_download(f["file_id"]))
    except (OSError, ValueError) as e:
        print("bad image:", clean(e))
        return say("One image could not be opened. Please send it again.")
    (DATA / "draft").mkdir(exist_ok=True)
    name = f"draft/{m['message_id']}.jpg"
    (DATA / name).write_bytes(jpg)
    s["draft"].append({"uid": f["file_unique_id"], "file": name, "mid": m["message_id"]})


def add_video(s, m):
    f = m.get("video") or m["document"]
    if f.get("file_size", 0) > 20_000_000:
        return say("⚠️ That video is over 20 MB, so Telegram won't pass it on. Send it as a normal video (not as a file), or make it shorter.")
    if any(d["uid"] == f["file_unique_id"] for d in s["videos"]):
        return
    (DATA / "draft").mkdir(exist_ok=True)
    src, name = Path("/tmp") / f"in_{m['message_id']}", f"draft/{m['message_id']}.mp4"
    try:
        src.write_bytes(tg_download(f["file_id"]))
        i = probe(src)
        if not 3 <= i["sec"] <= 900:
            return say("⚠️ A reel must be between 3 seconds and 15 minutes long.")
        video_916(src, DATA / name, i)
    except (subprocess.CalledProcessError, StopIteration, KeyError, ValueError, OSError) as e:
        print("bad video:", type(e).__name__)
        (DATA / name).unlink(missing_ok=True)
        return say("⚠️ That video could not be opened. Please send it again.")
    finally:
        src.unlink(missing_ok=True)
    s["videos"].append({"uid": f["file_unique_id"], "file": name, "mid": m["message_id"]})
    if not i["sound"]:
        say("🔇 This video has no sound. To add a bhajan, type cancel, add the music to the video, and send it again.")


def new_post(s, key, own, kind, ai, sources):
    pid = s["next_id"]
    s["next_id"] += 1
    folder = DATA / "queue" / str(pid)
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for i, x in enumerate(sources, 1):
        name = f"queue/{pid}/{i}{Path(x['file']).suffix}"
        shutil.move(str(DATA / x["file"]), str(DATA / name))
        files.append(name)
    post = {"id": pid, "kind": kind, "ai": ai, "name": key, "files": files,
            "caption": make_caption(key, own), "status": "waiting", "tries": 0}
    s["queue"].append(post)
    preview(s, post)


def finish(s, key, own):
    first, _, rest = own.partition(" ")
    ai = bool(CFG.get("ai_label"))
    if first.strip(" :,-").lower() == "real":
        ai, own = False, rest.strip(" :,-\n")
    videos = sorted(s["videos"], key=lambda x: x["mid"])
    for v in videos:
        new_post(s, key, own, "reel", ai, [v])
    s["videos"] = []
    if videos and not s["draft"]:
        return
    d = sorted(s["draft"], key=lambda x: x["mid"])
    if len(d) < 2:
        return say(f"I have {len(d)} image(s) and no video. A carousel needs at least 2 images. Send more, or send a video for a reel, then type the name again.")
    for group in split(d):
        new_post(s, key, own, "carousel", ai, group)
    s["draft"] = []


def times_of(kind):
    return CFG["reel_times"] if kind == "reel" else CFG["post_times"]


def preview(s, post):
    try:
        blobs = [(DATA / f).read_bytes() for f in post["files"]]
        if post["kind"] == "reel":
            if len(blobs[0]) < 49_000_000:
                tg("sendVideo", files={"video": ("reel.mp4", blobs[0], "video/mp4")}, chat_id=OWNER, width=W, height=H, supports_streaming="true")
        else:
            tg("sendMediaGroup", files={f"p{i}": (f"{i}.jpg", b, "image/jpeg") for i, b in enumerate(blobs)}, chat_id=OWNER,
               media=json.dumps([{"type": "photo", "media": f"attach://p{i}"} for i in range(len(blobs))]))
    except Exception as e:
        print("preview not sent:", clean(e))
    when = "It will post at the next free time: " + " or ".join(times_of(post["kind"])) + "." if s["live"] else \
        'Posting is OFF. Send "live on" when you are happy with this preview.'
    what = "Reel" if post["kind"] == "reel" else f"Carousel with {len(post['files'])} images"
    say(f"👆 Post {post['id']}: {what}\nAI label: {'yes' if post['ai'] else 'no'}\n\nCaption:\n{post['caption']}\n\n{when}\nTo remove it, send: skip")


def text(s, t):
    t = t.strip()
    low = " ".join(t.lower().split())
    stuck = [p for p in s["queue"] if p["status"] in ("unclear", "problem")]
    if low in ("/start", "help", "/help", "hi", "hello"):
        say(HELP)
    elif low == "live on":
        s["live"] = True
        say("✅ Posting is ON.\nCarousels: " + ", ".join(CFG["post_times"]) + "\nReels: " + ", ".join(CFG["reel_times"]))
    elif low == "live off":
        s["live"] = False
        s["now"] = False
        say("⏸ Posting is OFF. Nothing will be posted.")
    elif low == "replies on":
        if not s["replies"]:
            s["replies"], s["replies_since"], s["counts"] = True, datetime.now(TZ).isoformat(), {}
            s.pop("dm_off_until", None)
        say("✅ Comment replies are ON. I answer only comments made from now on.")
    elif low == "replies off":
        s["replies"] = False
        say("⏸ Comment replies are OFF.")
    elif low == "post now":
        if s["live"]:
            s["now"] = True
        else:
            say('Posting is OFF. Send "live on" first, then "post now".')
    elif low == "status":
        lines = [f"Post {p['id']}: {p['kind']}, {p['name']}, {p['status']}" for p in s["queue"]]
        say(f"Posting is {'ON' if s['live'] else 'OFF'}\nComment replies are {'ON' if s['replies'] else 'OFF'}\nInstant replies: {comments.cloud_status(s)}\nPosting timer: {comments.timer_status(s)}\nNot finished: {len(s['draft'])} images, {len(s['videos'])} videos\n" + ("\n".join(lines) or "No posts waiting."))
    elif low == "skip":
        w = [p for p in s["queue"] if p["status"] == "waiting"]
        if w:
            drop(s, w[-1])
            say(f"🗑 Post {w[-1]['id']} removed.")
        else:
            say("There is no waiting post to remove.")
    elif low == "cancel":
        for d in s["draft"] + s["videos"]:
            (DATA / d["file"]).unlink(missing_ok=True)
        s["draft"], s["videos"] = [], []
        say("🗑 Unfinished images and videos removed.")
    elif low in ("retry", "done"):
        if not stuck:
            say("No post needs that.")
        for p in stuck:
            if low == "done":
                drop(s, p)
            else:
                p["status"], p["tries"] = "waiting", 0
                p.pop("after", None)
        if stuck:
            say("Okay, marked as finished." if low == "done" else "Okay, it is back in the queue.")
    elif re.search(r"https?://\S*(chatgpt|openai)\.", low):
        say("⚠️ That is a ChatGPT link, not a picture, so I can't post it. Please send the image itself: long-press the image, Copy or Save, then send it here.")
    else:
        first, _, rest = t.partition(" ") if "\n" not in t.split(" ")[0] else t.partition("\n")
        key = ALIAS.get(first.strip(" :,-").lower())
        if key:
            finish(s, key, rest.strip(" :,-\n"))
        else:
            say("I don't know that name. Use one of: " + ", ".join(CAPS))


def is_video(m):
    return bool(m.get("video")) or str(m.get("document", {}).get("mime_type", "")).startswith("video/")


def is_image(m):
    return bool(m.get("photo")) or str(m.get("document", {}).get("mime_type", "")).startswith("image/")


def collect(s):
    msgs = []
    while True:
        ups = tg("getUpdates", offset=s["offset"], timeout=0, limit=100, allowed_updates='["message"]')
        if not ups:
            break
        s["offset"] = ups[-1]["update_id"] + 1
        msgs += [u["message"] for u in ups if "message" in u]
        if len(ups) < 100:
            break
    before = len(s["draft"]) + len(s["videos"])
    pending = None  # a caption typed on an album counts once the whole album is in
    named = False
    for m in sorted(msgs, key=lambda x: x["message_id"]):
        if m.get("from", {}).get("id") != OWNER or m["chat"].get("type") != "private":
            continue
        if pending and m.get("media_group_id") != pending[0]:
            text(s, pending[1])
            pending = None
        if is_image(m) or is_video(m):
            (add_video if is_video(m) else add_image)(s, m)
            if m.get("caption"):
                pending = (m.get("media_group_id") or m["message_id"], m["caption"])
                named = True
        elif m.get("text"):
            named = True
            text(s, m["text"])
    if pending:
        text(s, pending[1])
    if len(s["draft"]) + len(s["videos"]) > before and not named:
        say(f"📥 I have {len(s['draft'])} image(s) and {len(s['videos'])} video(s). Type the god name to finish.")


def drop(s, post):
    shutil.rmtree(DATA / "queue" / str(post["id"]), ignore_errors=True)
    s["queue"] = [p for p in s["queue"] if p["id"] != post["id"]]


# ---------- Instagram
def ig_token():
    seed = os.environ["IG_TOKEN"]
    f = DATA / "token.enc"
    if f.exists():
        try:
            j = json.loads(Fernet(os.environ["TOKEN_KEY"].encode()).decrypt(f.read_bytes()))
            if j["seed"] == hashlib.sha256(seed.encode()).hexdigest():
                hide(j["token"])
                return j["token"]
        except Exception:
            print("saved key not readable, using the one from setup")
    return seed


def hide(t):
    SECRETS.add(t)
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::add-mask::{t}")


def renew(s):
    """Instagram keys last 60 days. Renew weekly and store only encrypted."""
    mark = hashlib.sha256(os.environ["IG_TOKEN"].encode()).hexdigest()[:16]
    if s.get("seed") != mark:  # setup was run with a new key
        s["seed"], s["refreshed"] = mark, now().isoformat()
    if now() - datetime.fromisoformat(s["refreshed"]) < timedelta(days=7):
        return
    try:
        j = requests.get(f"{IG}/refresh_access_token", timeout=60,
                         params={"grant_type": "ig_refresh_token", "access_token": ig_token()}).json()
        new = j["access_token"]
    except Exception:
        age = (now() - datetime.fromisoformat(s["refreshed"])).days
        print("key renewal failed, will try again")
        if age >= 30 and s.get("warned") != now().date().isoformat():
            s["warned"] = now().date().isoformat()
            say(f"⚠️ The Instagram key could not be renewed for {age} days. It stops at 60 days. Please run the setup command again.")
        return
    hide(new)
    seed = hashlib.sha256(os.environ["IG_TOKEN"].encode()).hexdigest()
    (DATA / "token.enc").write_bytes(Fernet(os.environ["TOKEN_KEY"].encode()).encrypt(
        json.dumps({"seed": seed, "token": new}).encode()))
    s["refreshed"] = now().isoformat()


def ig(method, path, **p):
    kw = {"params": p} if method == "GET" else {"data": p}
    try:
        r = requests.request(method, f"{IG}/{CFG['graph_version']}/{path}", timeout=90,
                             headers={"Authorization": "Bearer " + ig_token()}, **kw)
    except requests.RequestException as e:
        raise IGError("No clear answer from Instagram: " + type(e).__name__)
    try:
        j = r.json()
    except ValueError:
        raise IGError(f"Instagram gave no clear answer (HTTP {r.status_code})")
    if "error" in j:
        e = j["error"]
        raise IGError(clean(e.get("error_user_msg") or e.get("message")), e.get("code"), e.get("error_subcode"))
    return j


def wait_ready(cid):
    for _ in range(36):
        j = ig("GET", cid, fields="status_code,status")
        if j.get("status_code") in ("FINISHED", "PUBLISHED"):
            return
        if j.get("status_code") in ("ERROR", "EXPIRED"):
            m = str(j.get("status", "")) or "Instagram could not process the file"
            raise IGError(m, sub=2207009 if "2207009" in m or "aspect" in m.lower() else None)
        time.sleep(POLL)
    raise IGError("Instagram took too long to process the file")


def photo_items(post, sha):
    ids = []
    for f in post["files"]:
        url = f"{RAW}/{REPO}/{sha}/{f}"
        for _ in range(6):
            if requests.head(url, timeout=30, allow_redirects=True).status_code == 200:
                break
            time.sleep(POLL)
        ids.append(ig("POST", f"{IG_ID}/media", image_url=url, is_carousel_item="true")["id"])
    for c in ids:
        wait_ready(c)
    return ids


def upload(c, path):
    uri = c.get("uri") or f"{RUP}/ig-api-upload/{CFG['graph_version']}/{c['id']}"
    if not uri.startswith(RUP + "/"):
        raise IGError("Unexpected upload address")
    body = path.read_bytes()
    r = requests.post(uri, data=body, timeout=600, headers={"Authorization": "OAuth " + ig_token(),
                      "offset": "0", "file_size": str(len(body))})
    if r.status_code >= 300:
        raise IGError(f"Video upload failed (HTTP {r.status_code})")


def reel(post):
    p = dict(media_type="REELS", upload_type="resumable", caption=post["caption"], share_to_feed="true")
    if post["ai"]:
        p["is_ai_generated"] = "true"
    c = ig("POST", f"{IG_ID}/media", **p)
    upload(c, DATA / post["files"][0])
    wait_ready(c["id"])
    return c["id"]


def clip_items(post):
    ids = []
    for f in post["files"]:
        mp4 = Path("/tmp") / f"clip_{post['id']}_{Path(f).stem}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(DATA / f),
                        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "5", "-c:v", "libx264",
                        "-preset", "veryfast", "-tune", "stillimage", "-crf", "18", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(mp4)], check=True)
        c = ig("POST", f"{IG_ID}/media", media_type="VIDEO", is_carousel_item="true", upload_type="resumable")
        upload(c, mp4)
        ids.append(c["id"])
        mp4.unlink()
    for c in ids:
        wait_ready(c)
    return ids


def carousel(post, ids):
    p = dict(media_type="CAROUSEL", children=",".join(ids), caption=post["caption"])
    if post["ai"]:
        p["is_ai_generated"] = "true"
    cid = ig("POST", f"{IG_ID}/media", **p)["id"]
    wait_ready(cid)
    return cid


def find_live(s, post, since):
    for m in ig("GET", f"{IG_ID}/media", fields="id,caption,timestamp", limit=5).get("data", []):
        t = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if m["id"] not in s["posted"] and t >= since - timedelta(minutes=2) and m.get("caption", "").strip() == post["caption"].strip():
            return m["id"]


def was_cropped(mid):
    try:
        for c in ig("GET", f"{mid}/children", fields="media_type,media_url").get("data", []):
            if c.get("media_type") == "IMAGE" and c.get("media_url"):
                im = Image.open(io.BytesIO(requests.get(c["media_url"], timeout=60).content))
                return im.width / im.height > 0.6
    except Exception as e:
        print("size check skipped:", clean(e))
    return False


def publish(s, post, sha):
    """Returns True when the post went live."""
    try:
        if post["kind"] == "reel":
            cid = reel(post)
        else:
            if s["mode"] == "photo":
                try:
                    ids = photo_items(post, sha)
                except IGError as e:
                    if e.code == 36003 or e.sub == 2207009 or "aspect" in str(e).lower():
                        s["mode"] = "clip"
                        say("Instagram refused 9:16 photos, so I am sending them as still 9:16 clips. Nothing is cut.")
                        ids = clip_items(post)
                    else:
                        raise
            else:
                ids = clip_items(post)
            cid = carousel(post, ids)
    except Exception as e:
        post["tries"] += 1
        post["after"] = (now() + timedelta(minutes=20)).isoformat()
        if post["tries"] >= 3:
            post["status"] = "problem"
        say(f"⚠️ Post {post['id']} did not go out: {e}\n" + ('Send "retry" to try again or "done" to remove it.'
            if post["status"] == "problem" else "I will try again in about 20 minutes."))
        print("post failed:", clean(e))
        return False
    # Saved before publishing: if anything stops now, this post is never sent twice by itself.
    post["status"] = "unclear"
    save(s)
    began, mid = datetime.now(TZ), None
    try:
        mid = ig("POST", f"{IG_ID}/media_publish", creation_id=cid)["id"]
    except Exception as e:
        print("publish answer:", clean(e))
        for _ in range(3):
            time.sleep(POLL)
            try:
                mid = find_live(s, post, began)
            except Exception:
                pass
            if mid:
                break
    if not mid:
        say(f"❓ I am not sure post {post['id']} went live. Please look at your page. Send \"done\" if it is there, or \"retry\" if it is not.")
        return False
    s["posted"] = (s["posted"] + [mid])[-30:]
    link = ""
    try:
        link = ig("GET", mid, fields="permalink").get("permalink", "")
    except Exception:
        pass
    extra = ""
    if post["kind"] == "carousel" and s["mode"] == "photo" and was_cropped(mid):
        s["mode"] = "clip"
        extra = "\n⚠️ Instagram cut these photos. From the next post I will use still 9:16 clips so nothing is cut."
    drop(s, post)
    say(f"✅ Posted {post['kind']}: {post['name']}\n{link}{extra}")
    return True


def due_slot(s, kind):
    n = now()
    for t in times_of(kind):
        h, m = map(int, t.split(":"))
        at = n.replace(hour=h, minute=m, second=0, microsecond=0)
        key = f"{n.date()} {kind} {t}"
        if key not in s["used"] and at <= n < at + timedelta(minutes=CFG["late_limit_minutes"]):
            return key


def main():
    s = load()
    for p in s["queue"]:
        if p["status"] == "unclear" and not p.get("told"):
            p["told"] = True
            say(f"❓ Post {p['id']} stopped halfway. Check your page, then send \"done\" if it is there or \"retry\" if it is not.")
    collect(s)
    renew(s)
    comments.sync(s, ig, IG_ID, ig_token(), IGError, say)
    sha = save(s)
    asked = s.pop("now", False)
    waiting = [p for p in s["queue"] if p["status"] == "waiting"]
    ready = [p for p in waiting if not p.get("after") or now() >= datetime.fromisoformat(p["after"])]
    if asked and waiting and not ready:
        s["now"] = True  # a failed post is resting before its next try
    elif asked and not ready:
        say("There is no post waiting. Send images or a video first.")
    plan = [(ready[0], None)] if asked and ready else []
    for kind in ("carousel", "reel"):
        slot = due_slot(s, kind)
        nxt = next((p for p in ready if p["kind"] == kind and all(p is not x for x, _ in plan)), None)
        if slot and nxt:
            plan.append((nxt, slot))
    for post, slot in plan if s["live"] else []:
        sent = publish(s, post, sha)
        if slot and (sent or post["status"] != "waiting"):
            s["used"] = (s["used"] + [slot])[-40:]
        elif not slot and not sent and post["status"] == "waiting":
            s["now"] = True
        sha = save(s)
    if asked:
        save(s)
    if s["replies"]:
        comments.answer(s, ig, IG_ID, CFG, IGError, save, say)
        save(s)
    print("finished; waiting posts:", len(s["queue"]))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("STOPPED:", type(e).__name__, clean(e))
        say(f"⚠️ The robot stopped: {e}")
        sys.exit(1)
