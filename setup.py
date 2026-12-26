"""Connects Telegram, Instagram and GitHub. Keys are typed hidden and go only to GitHub's secret store."""
import base64, getpass, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "divine-place-autopost"
BOT = "divineplace_poster_bot"
TG = os.environ.get("TG_BASE", "https://api.telegram.org")
IG = os.environ.get("IG_BASE", "https://graph.instagram.com")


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
    print("\n--- 1 of 3: Telegram ---")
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
    print("\n--- 2 of 3: Instagram ---")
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


def github(secrets):
    print("\n--- 3 of 3: GitHub ---")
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


if __name__ == "__main__":
    print("Divine Place autopost setup. Nothing is posted or answered until you turn it on in your bot.")
    tt, owner = telegram()
    it, igid = instagram()
    full = github({"TG_TOKEN": tt, "TG_OWNER": owner, "IG_TOKEN": it, "IG_USER_ID": igid})
    print(f"\n✅ Setup finished: github.com/{full}\nSend 2 images or one video to @{BOT}, then type: ganesh\nA preview comes back in Telegram. \nPosting is OFF until you send: live on\nComment replies are OFF until you send: replies on")
