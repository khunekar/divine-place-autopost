"""Connects Telegram, Instagram and GitHub. Keys are typed hidden and go only to GitHub's secret store."""
import base64, getpass, hashlib, hmac, io, json, os, platform, re, secrets as rnd, shutil, subprocess, sys, tarfile, tempfile, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

import rules

HERE = Path(__file__).resolve().parent
REPO = "divine-place-autopost"
BOT = "divineplace_poster_bot"
TG = os.environ.get("TG_BASE", "https://api.telegram.org")
IG = os.environ.get("IG_BASE", "https://graph.instagram.com")
NODE = os.environ.get("NODE_BASE", "https://nodejs.org/dist")
GH = os.environ.get("GH_API", "https://api.github.com")
WRANGLER = "wrangler@4.177.0"
VERIFY = "divineplace"


def get(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except ValueError:
            return {}
    except (urllib.error.URLError, TimeoutError):
        sys.exit("\nNo internet connection. Please check it and run the same command again.")


def quiet_stop(kind, err, tb):
    """Error details can contain a key, so they are never printed."""
    if kind is KeyboardInterrupt:
        print("\nStopped. Run the same command again any time.")
    else:
        line = tb
        while line.tb_next:
            line = line.tb_next
        print(f"\nSetup stopped because of an unexpected problem ({kind.__name__}, line {line.tb_lineno}).\nYour keys were not shown. Run the same command again.")


sys.excepthook = quiet_stop


def ask_key(prompt):
    raw = getpass.getpass(prompt)
    print("Received, checking..." if raw.strip() else "Nothing was pasted.")
    return raw


def telegram_key(raw):
    """Finds the key even if it was pasted several times or with other text."""
    found = set(re.findall(r"\d{6,12}:[A-Za-z0-9_-]{35}", raw))
    return found.pop() if len(found) == 1 else ""


def instagram_key(raw):
    s = re.sub(r"\x1b\[[0-9;]*[A-Za-z~]|\s", "", raw)
    whole = re.fullmatch(r"(.{40,}?)\1*", s)
    s = whole.group(1) if whole else s
    return s if re.fullmatch(r"[A-Za-z0-9_-]{40,}", s) else ""


def run(*a, cwd=HERE, text=None, ok=False):
    r = subprocess.run(a, cwd=cwd, input=text, capture_output=True, text=True)
    if r.returncode and not ok:
        sys.exit(f"\nThis step failed: {' '.join(a[:4])}\n{r.stderr.strip()}\nRun the same command again after fixing it.")
    return r


def telegram():
    print("\n--- 1 of 4: Telegram ---")
    print(f"In Telegram, open the BotFather chat and copy the key (token) for @{BOT}.")
    while True:
        t = telegram_key(ask_key("Paste the Telegram key ONE time (you will see nothing), then press Enter: "))
        me = get(f"{TG}/bot{t}/getMe") if t else {}
        if me.get("ok"):
            break
        print("That key did not work. Please copy it again.")
    print("Connected to @" + me["result"]["username"])
    while True:
        ups = get(f"{TG}/bot{t}/getUpdates?timeout=0").get("result", [])
        people = {}
        for u in ups:
            m = u.get("message", {})
            if m.get("chat", {}).get("type") == "private":
                people[m["from"]["id"]] = m["from"]
        for i, p in people.items():
            name = " ".join(filter(None, [p.get("first_name"), p.get("last_name")]))
            user = f" (@{p['username']})" if p.get("username") else ""
            if input(f"Is this your Telegram account: {name}{user}? y/n: ").strip().lower() == "y":
                return t, str(i)
        input(f"Send the word hi to @{BOT} from your phone, then press Enter here: ")


def comment_check(t, uid):
    h = {"Authorization": "Bearer " + t}
    posts = get(f"{IG}/v26.0/{uid}/media?fields=id&limit=1", h).get("data", [])
    if not posts:
        return print("Could not test comments because no post was found.")
    if "data" in get(f"{IG}/v26.0/{posts[0]['id']}/comments?limit=1", h):
        print("Reading comments works.")
    else:
        print("This key can post, but it can NOT read comments. For comment replies, make a new key with")
        print("instagram_business_manage_comments and instagram_business_manage_messages allowed, then run this again.")


def instagram():
    print("\n--- 2 of 4: Instagram ---")
    print("On developers.facebook.com, in your app: Instagram > API setup with Instagram login > Generate token.")
    while True:
        t = instagram_key(ask_key("Paste the Instagram key ONE time (you will see nothing), then press Enter: "))
        try:
            me = get(f"{IG}/v26.0/me?fields=user_id,username", {"Authorization": "Bearer " + t}) if t else {}
        except ValueError:
            me = {}
        if me.get("user_id") and input(f"Post to @{me['username']}? y/n: ").strip().lower() == "y":
            comment_check(t, str(me["user_id"]))
            return t, str(me["user_id"])
        if not me.get("user_id"):
            print("That key did not work. Please generate and copy it again.")


def node_path():
    """Cloudflare's tool needs a new Node. If the laptop has an older one, a private copy is used and nothing else changes."""
    def good(exe):
        try:
            v = subprocess.run([exe, "-v"], capture_output=True, text=True).stdout.strip().lstrip("v").split(".")
            return tuple(map(int, v[:2])) >= (22, 19)
        except (OSError, ValueError):
            return False
    have = shutil.which("node")
    if have and shutil.which("npx") and good(have):
        return os.environ["PATH"]
    home = Path.home() / ".local/share/divine-place-node"
    if not good(str(home / "bin/node")):
        cpu = {"x86_64": "x64", "aarch64": "arm64"}.get(platform.machine())
        if not cpu:
            sys.exit("This laptop's processor is not supported by the Cloudflare tool.")
        print("Downloading a helper program (Node, about 55 MB)...")
        with urllib.request.urlopen(f"{NODE}/latest-v22.x/SHASUMS256.txt", timeout=60) as r:
            want, name = next(x.split() for x in r.read().decode().splitlines() if x.endswith(f"-linux-{cpu}.tar.gz"))
        with urllib.request.urlopen(f"{NODE}/latest-v22.x/{name}", timeout=600) as r:
            raw = r.read()
        if hashlib.sha256(raw).hexdigest() != want:
            sys.exit("The download was damaged. Run the same command again.")
        shutil.rmtree(home, ignore_errors=True)
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home.parent) as d:
            with tarfile.open(fileobj=io.BytesIO(raw)) as t:
                t.extractall(d, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
            (Path(d) / name.removesuffix(".tar.gz")).rename(home)
    return f"{home / 'bin'}:{os.environ['PATH']}"


def private():
    """Kept only on this laptop, so the Cloudflare address stays the same after every update."""
    f = Path.home() / ".config/divine-place-autopost/private.json"
    p = json.loads(f.read_text()) if f.exists() else {}
    if not p.get("other_bot"):
        print("Does another Instagram account in the same Meta app still use an older bot? Most people: just press Enter.")
        print("If yes, copy the Callback URL from the Meta page: Instagram > API setup with Instagram login > Configure webhooks.")
    while not p.get("other_bot"):
        x = input("Paste the older bot's address, or press Enter for none: ").strip()
        if not x:
            p["other_bot"] = "none"
        elif re.fullmatch(r"https://[\w.-]+/\S*", x) and ".workers.dev/hook/" not in x:
            p["other_bot"] = x
        else:
            print("That is not an older bot's address. It starts with https://")
    p.setdefault("robot_key", rnd.token_urlsafe(32))
    remember(p)
    return p


def remember(p):
    f = Path.home() / ".config/divine-place-autopost/private.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.touch(mode=0o600)
    f.write_text(json.dumps(p))


def wrangler():
    env = dict(os.environ, PATH=node_path(), npm_config_ignore_scripts="true", npm_config_update_notifier="false",
               WRANGLER_SEND_METRICS="false", WRANGLER_HIDE_BANNER="true")
    return ["npx", "--yes", WRANGLER], dict(cwd=HERE / "worker", env=env)


def start_robot(full, key):
    """Starts one run with this key. This is also the test that the key is right."""
    req = urllib.request.Request(f"{GH}/repos/{full}/actions/workflows/autopost.yml/dispatches", data=b'{"ref":"main"}', method="POST",
                                 headers={"Authorization": "Bearer " + key, "Accept": "application/vnd.github+json", "User-Agent": "divine-place-setup"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status < 300
    except (urllib.error.URLError, TimeoutError):
        return False


def timer(full):
    """Cloudflare starts the GitHub robot every 5 minutes, so posts go out on time."""
    print("\n--- Last step: the posting timer ---")
    p = private()
    if p.get("timer") == full and input("Your timer key is already saved. Keep it? y/n: ").strip().lower() == "y":
        return
    q = urllib.parse.urlencode({"name": "Divine Place timer", "description": "Lets Cloudflare start the autopost robot",
                                "target_name": full.split("/")[0], "expires_in": "none", "actions": "write"})
    print(f"""Make one small GitHub key. It can only start this one project.

1. Open this page in your browser:
   https://github.com/settings/personal-access-tokens/new?{q}
2. At "Repository access" choose "Only select repositories", then pick: {full.split("/")[1]}
3. Change nothing else. Press "Generate token" and copy the key.
""")
    while True:
        key = instagram_key(ask_key("Paste the GitHub key ONE time (you will see nothing), then press Enter: "))
        if key.startswith("github_pat_") and start_robot(full, key):
            break
        print("That key could not start the robot. Check step 2 (the right project) and that Actions says \"Read and write\", then copy it again.")
    tool, where = wrangler()
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "key.json"
        f.touch(mode=0o600)
        f.write_text(json.dumps({"GH_KEY": key, "REPO": full}))
        if subprocess.run([*tool, "secret", "bulk", str(f)], capture_output=True, **where).returncode:
            sys.exit("The key works, but Cloudflare did not save it. Run the same command again.")
    p["timer"] = full
    remember(p)
    print("The timer is on. ✅ Cloudflare starts your robot every 5 minutes.")


def cloudflare():
    print("\n--- 3 of 4: Cloudflare, instant comment replies ---")
    p = private()
    rules.write()
    tool, where = wrangler()
    env = where["env"]
    print("Getting the Cloudflare tool ready (first time takes a minute)...")
    if subprocess.run([*tool, "--version"], cwd=HERE / "worker", env=env, capture_output=True).returncode:
        sys.exit("The Cloudflare tool could not be downloaded. Check the internet and run the same command again.")
    while subprocess.run([*tool, "whoami", "--json"], cwd=HERE / "worker", env=env, capture_output=True).returncode:
        input("Your browser will open Cloudflare. Sign in (or sign up free), then press Allow. Press Enter to open it: ")
        subprocess.run([*tool, "login"], cwd=HERE / "worker", env=env)
    with tempfile.TemporaryDirectory() as d:
        out, sec = Path(d) / "out", Path(d) / "secrets.json"
        sec.touch(mode=0o600)
        sec.write_text(json.dumps({"ROBOT_KEY": p["robot_key"], "OTHER_BOT": p["other_bot"]}))
        print("If it asks to register a workers.dev subdomain, answer y and type any free name, for example: divineplace108\n")
        r = subprocess.run([*tool, "deploy", "--secrets-file", str(sec)], cwd=HERE / "worker", env=dict(env, WRANGLER_OUTPUT_FILE_PATH=str(out)))
        rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    url = next((t for x in rows if x.get("type") == "deploy" for t in x.get("targets") or [] if ".workers.dev" in t), None)
    if r.returncode or not url:
        sys.exit("\nCloudflare did not finish. If it asked you to confirm your email, open that email first. Then run the same command again.")
    url = url if url.startswith("http") else "https://" + url
    hook = f"{url}/hook/" + hmac.new(p["robot_key"].encode(), b"hook", hashlib.sha256).hexdigest()[:32]
    print("Checking that it answers (a new address can take a few minutes)...")
    for _ in range(40):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{hook}?hub.mode=subscribe&hub.verify_token={VERIFY}&hub.challenge=ok108", headers={"User-Agent": "divine-place-setup"}), timeout=20) as r:
                if r.read() == b"ok108":
                    print("It answers. ✅")
                    return url, p["robot_key"], hook
        except (OSError, ValueError):
            pass
        time.sleep(float(os.environ.get("WAIT", "8")))
    sys.exit("The new address does not answer yet. Wait 10 minutes and run the same command again.")


def saved_setup():
    """The project page from an earlier setup, if all its keys are still stored there."""
    user = run("gh", "api", "user", "--jq", ".login").stdout.strip()
    r = run("gh", "secret", "list", "-R", f"{user}/{REPO}", ok=True)
    have = {x.split("\t")[0] for x in r.stdout.splitlines()}
    return r.returncode == 0 and {"TG_TOKEN", "TG_OWNER", "IG_TOKEN", "IG_USER_ID", "TOKEN_KEY"} <= have


def github(secrets):
    print("\n--- 4 of 4: GitHub ---")
    user = run("gh", "api", "user", "--jq", ".login").stdout.strip()
    full = f"{user}/{REPO}"
    exists = run("gh", "repo", "view", full, ok=True).returncode == 0
    if not exists:
        print(f"This makes a PUBLIC page: github.com/{full}\nAnyone can see the images waiting there. Your keys stay secret.")
        if input("Create it? y/n: ").strip().lower() != "y":
            sys.exit("Stopped. Nothing was created.")
        run("gh", "repo", "create", full, "--public")
    old = [x.split("\t")[0] for x in run("gh", "secret", "list", "-R", full).stdout.splitlines()]
    if "TOKEN_KEY" not in old:
        secrets["TOKEN_KEY"] = base64.urlsafe_b64encode(os.urandom(32)).decode()
    for k, v in secrets.items():
        run("gh", "secret", "set", k, "-R", full, text=v)
    url = f"https://github.com/{full}.git"
    who = ("-c", f"user.name={user}", "-c", f"user.email={user}@users.noreply.github.com")
    with tempfile.TemporaryDirectory() as d:
        if not run("git", "ls-remote", "--heads", url, "data").stdout.strip():
            (Path(d) / "state.json").write_text(json.dumps({"refreshed": datetime.now(timezone.utc).isoformat()}))
            run("git", "init", "-q", "-b", "data", cwd=d)
            run("git", "add", "-A", cwd=d)
            run("git", *who, "commit", "-q", "-m", "data", cwd=d)
            run("git", "push", "-q", url, "data", cwd=d)
    if not (HERE / ".git").exists():
        run("git", "init", "-q", "-b", "main")
    run("git", "add", "-A")
    run("git", *who, "commit", "-q", "--allow-empty", "-m", "Autopost code")
    run("git", "push", "-q", "--force", url, "HEAD:main")
    run("gh", "repo", "edit", full, "--default-branch", "main")
    for _ in range(12):
        if run("gh", "workflow", "run", "autopost.yml", "-R", full, "--ref", "main", ok=True).returncode == 0:
            break
        time.sleep(5)
    else:
        print(f"Open github.com/{full}/actions and press Run workflow once.")
    return full


def for_meta(hook):
    old = private()["other_bot"]
    print(f"""
------------------------------------------------------------
FOR THE META PAGE (keep the address private, like a key)

Callback URL:  {hook}
Verify token:  {VERIFY}
{"" if old == "none" else chr(10) + "Older bot address, only if you want to go back:  " + old + chr(10)}------------------------------------------------------------""")


def restore():
    """Some apps drop files whose names start with a dot, so copies are kept under plain names."""
    for a, b in (("workflow.yml", ".github/workflows/autopost.yml"), ("gitignore.txt", ".gitignore")):
        if (HERE / a).exists():
            (HERE / b).parent.mkdir(parents=True, exist_ok=True)
            (HERE / b).write_text((HERE / a).read_text("utf-8"), "utf-8")


if __name__ == "__main__":
    restore()
    print("Divine Place autopost setup. Nothing is posted or answered until you turn it on in your bot.")
    if saved_setup() and input("\nYour keys are already saved. Keep them and only update the code? y/n: ").strip().lower() == "y":
        url, key, hook = cloudflare()
        full = github({"WORKER_URL": url, "ROBOT_KEY": key})
        timer(full)
        print(f"\n✅ Update finished: github.com/{full}\nYour keys, waiting posts and on/off choices are unchanged.")
        for_meta(hook)
        sys.exit()
    tt, owner = telegram()
    it, igid = instagram()
    url, key, hook = cloudflare()
    full = github({"TG_TOKEN": tt, "TG_OWNER": owner, "IG_TOKEN": it, "IG_USER_ID": igid, "WORKER_URL": url, "ROBOT_KEY": key})
    timer(full)
    print(f"\n✅ Setup finished: github.com/{full}\nSend 2 images or one video to @{BOT}, then type: ganesh\nA preview comes back in Telegram. \nPosting is OFF until you send: live on\nComment replies are OFF until you send: replies on")
    for_meta(hook)
