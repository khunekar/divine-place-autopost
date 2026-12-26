// Answers new Instagram comments within seconds. Runs on Cloudflare.
import { DurableObject } from "cloudflare:workers";
import R from "./rules.json";
import { make } from "./classify.js";

const { classify, captionGod } = make(R);
const NO_ACCESS = [3, 10, 200], SLOW_DOWN = [4, 17, 32, 613], MINUTE = 60e3, DAY = 86400e3;
const PER_HOUR = 240;
const VERIFY = "divineplace"; // only used once, when Meta checks the address. The address itself is the secret.

let ids; // the page's own Instagram numbers, told by the GitHub robot

const enc = new TextEncoder();
async function hmac(key, text) {
  const k = await crypto.subtle.importKey("raw", enc.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, enc.encode(text)));
}
const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
async function same(env, a, b) {
  return crypto.subtle.timingSafeEqual(await hmac(env.ROBOT_KEY, a), await hmac(env.ROBOT_KEY, b));
}

export default {
  // Every 5 minutes: starts the GitHub robot, which posts at the set times. GitHub's own timer is not reliable.
  async scheduled(event, env) {
    if (!env.GH_KEY) return;
    let status = 0;
    try {
      const r = await fetch(`${env.GH_API || "https://api.github.com"}/repos/${env.REPO}/actions/workflows/autopost.yml/dispatches`, {
        method: "POST", signal: AbortSignal.timeout(20e3), body: JSON.stringify({ ref: "main" }),
        headers: { Authorization: "Bearer " + env.GH_KEY, Accept: "application/vnd.github+json", "User-Agent": "divine-place-timer", "Content-Type": "application/json" },
      });
      status = r.status;
    } catch {}
    await env.ROBOT.get(env.ROBOT.idFromName("divine_place_")).woke(status);
  },

  async fetch(req, env) {
    const url = new URL(req.url);
    const robot = env.ROBOT.get(env.ROBOT.idFromName("divine_place_"));

    if (req.method === "POST" && ["/sync", "/claim", "/release"].includes(url.pathname)) {
      if (!(await same(env, req.headers.get("Authorization") || "", "Bearer " + env.ROBOT_KEY))) return new Response("no", { status: 403 });
      const data = await req.json();
      if (url.pathname === "/sync") return Response.json(await robot.sync(data));
      return Response.json(url.pathname === "/claim" ? await robot.claim(data.list, data.limit) : await robot.release(data.list));
    }

    if (!(await same(env, url.pathname, "/hook/" + hex(await hmac(env.ROBOT_KEY, "hook")).slice(0, 32)))) return new Response("not found", { status: 404 });
    if (req.method === "GET") {
      const q = url.searchParams;
      const ok = q.get("hub.mode") === "subscribe" && q.get("hub.verify_token") === VERIFY;
      return new Response(ok ? q.get("hub.challenge") : "no", { status: ok ? 200 : 403 });
    }

    const body = await req.text();
    let entries;
    try {
      entries = JSON.parse(body).entry || [];
    } catch {
      return new Response("bad", { status: 400 });
    }
    ids ||= await robot.ids();
    if (!ids) return new Response("not ready", { status: 503 }); // Meta tries again later
    const mine = entries.filter((e) => ids.includes(String(e.id)));
    if (mine.length) {
      const found = mine.flatMap((e) => e.changes || []).filter((c) => c.field === "comments").map((c) => c.value);
      await robot.comments(found); // an error here gives Meta a 500, and Meta sends it again
    }
    if (mine.length === entries.length) return new Response("ok");

    if (!env.OTHER_BOT.startsWith("http")) return new Response("ok");

    // Another account: passed to its own bot unchanged, and Meta gets that bot's own answer.
    const headers = new Headers();
    for (const h of ["content-type", "user-agent", "x-hub-signature", "x-hub-signature-256"]) {
      if (req.headers.has(h)) headers.set(h, req.headers.get(h));
    }
    try {
      const r = await fetch(env.OTHER_BOT, { method: "POST", headers, body });
      return new Response(r.body, { status: r.status });
    } catch {
      return new Response("other bot did not answer", { status: 502 });
    }
  },
};

class IGError extends Error {
  constructor(message, code) {
    super(message);
    this.code = code;
  }
}

export class Robot extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, at INTEGER) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS people (who TEXT PRIMARY KEY, at INTEGER) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS todo (id TEXT PRIMARY KEY, kind TEXT, text TEXT, post TEXT, reply TEXT, at INTEGER) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS alerts (n INTEGER PRIMARY KEY, text TEXT);
      CREATE TABLE IF NOT EXISTS memo (k TEXT PRIMARY KEY, v TEXT) WITHOUT ROWID;`);
  }

  get(k, other = null) {
    const r = this.sql.exec("SELECT v FROM memo WHERE k = ?", k).toArray()[0];
    return r ? JSON.parse(r.v) : other;
  }
  set(k, v) {
    this.sql.exec("INSERT OR REPLACE INTO memo VALUES (?, ?)", k, JSON.stringify(v));
  }
  on() {
    const me = this.get("me");
    return Boolean(me?.on && me.token && this.get("stopped") !== me.since);
  }
  ids() {
    return this.get("me")?.ids;
  }
  alert(text) {
    this.sql.exec("INSERT INTO alerts (text) VALUES (?)", text);
  }
  /** True only the first time. */
  first(table, column, value) {
    return this.sql.exec(`INSERT OR IGNORE INTO ${table} (${column}, at) VALUES (?, ?) RETURNING at`, value, Date.now()).toArray().length > 0;
  }
  count(table) {
    return this.sql.exec(`SELECT COUNT(*) AS n FROM ${table}`).one().n;
  }

  // ---------- from Instagram
  async comments(list) {
    this.set("last", Date.now());
    if (!this.on()) return;
    const me = this.get("me");
    for (const v of list) {
      const user = (v.from?.username || "").toLowerCase(), post = String(v.media?.id || ""), id = String(v.id || "");
      const inside = v.parent_id && ![id, post].includes(String(v.parent_id)); // a reply under someone's comment
      if (!id || !post || inside || user === me.name || me.ids.includes(String(v.from?.id))) continue;
      const text = v.text || "";
      const [kind, extra] = classify(text);
      if (kind === "skip" || !this.first("seen", "id", id)) continue;
      if (kind === "owner" || (kind === "buy" && extra)) this.alert(`@${user || "?"}: ${text.slice(0, 150)}`);
      if (kind === "owner" || !this.first("people", "who", `${user || id}|${post}|${kind}`)) continue;
      this.sql.exec("INSERT INTO todo VALUES (?, ?, ?, ?, NULL, ?)", id, kind, text, post, Date.now());
    }
    if (this.count("todo") && !(await this.ctx.storage.getAlarm())) await this.ctx.storage.setAlarm(Date.now());
  }

  // ---------- answers one comment at a time
  async alarm() {
    if (!this.on()) return;
    const now = Date.now();
    this.sql.exec("DELETE FROM todo WHERE at < ? OR (kind = 'god' AND at < ?)", now - 6 * DAY, now - DAY);
    const wait = this.get("pause", 0);
    if (wait > now) return this.ctx.storage.setAlarm(wait);
    const hour = Math.floor(now / 3600e3), used = this.get("hour", [0, 0]);
    if (used[0] === hour && used[1] >= PER_HOUR) return this.ctx.storage.setAlarm((hour + 1) * 3600e3);
    const c = this.sql.exec("SELECT * FROM todo ORDER BY kind = 'god', at LIMIT 1").toArray()[0];
    if (!c) return;
    // Crossed off before sending, so a sudden stop can never answer someone twice.
    this.sql.exec("DELETE FROM todo WHERE id = ?", c.id);
    this.set("hour", [hour, used[0] === hour ? used[1] + 1 : 1]);
    await this.ctx.storage.sync();
    try {
      c.reply ||= c.kind === "buy" ? await this.sendLink(c) : await this.godReply(c);
      await this.ig("POST", `${c.id}/replies`, { message: c.reply });
      this.set("sent_" + c.kind, this.get("sent_" + c.kind, 0) + 1);
    } catch (e) {
      if (SLOW_DOWN.includes(e.code)) {
        this.sql.exec("INSERT OR IGNORE INTO todo VALUES (?, ?, ?, ?, ?, ?)", c.id, c.kind, c.text, c.post, c.reply || null, c.at);
        this.set("pause", now + 15 * MINUTE);
      } else if (NO_ACCESS.includes(e.code) || e.code === 368) {
        this.set("stopped", this.get("me").since);
        this.sql.exec("DELETE FROM todo");
        this.alert(`⚠️ Comment replies are now OFF because Instagram refused: ${e.message}`);
      } else {
        this.set("lost", this.get("lost", 0) + 1); // no clear answer: never sent again, to avoid a double reply
      }
    }
    if (this.count("todo")) await this.ctx.storage.setAlarm(Math.max(this.get("pause", 0), Date.now() + 1500 + Math.random() * 2000));
  }

  pick(box, options) {
    const recent = this.get("recent_" + box, []);
    const free = options.map((_, i) => i).filter((i) => !recent.includes(i));
    const i = free[Math.floor(Math.random() * free.length)];
    this.set("recent_" + box, [...recent, i].slice(-Math.floor(options.length / 2)));
    return options[i];
  }

  async godReply(c) {
    let god = this.get("post_" + c.post);
    if (god === null) {
      try {
        god = captionGod((await this.ig("GET", c.post, { fields: "caption" })).caption) || "";
        this.set("post_" + c.post, god);
      } catch {
        god = ""; // the comment itself already names a god
      }
    }
    const key = classify(c.text, god || null)[1];
    return this.pick(key, R.replies[key]);
  }

  async sendLink(c) {
    if (this.get("dm_off", 0) < Date.now()) {
      const text = this.pick("dm", R.say.dm).replace("{link}", R.link);
      try {
        await this.ig("POST", `${this.get("me").ids[0]}/messages`, { recipient: JSON.stringify({ comment_id: c.id }), message: JSON.stringify({ text }) });
        return this.pick("sent", R.say.sent);
      } catch (e) {
        if (SLOW_DOWN.includes(e.code) || e.code === 368) throw e;
        if (NO_ACCESS.includes(e.code)) {
          this.set("dm_off", Date.now() + DAY);
          if (!this.get("dm_told")) {
            this.set("dm_told", true);
            this.alert('ℹ️ Instagram does not allow DMs to everyone yet, so buyers get the "link in bio" reply. Please make sure your store link is in your bio. I will try DMs again once a day.');
          }
        }
      }
    }
    return this.pick("bio", R.say.bio);
  }

  async ig(method, path, params) {
    const base = `${this.env.GRAPH || "https://graph.instagram.com"}/${R.version}/${path}`, form = new URLSearchParams(params);
    const headers = { Authorization: "Bearer " + this.get("me").token };
    let j;
    try {
      const r = await fetch(method === "GET" ? `${base}?${form}` : base, { method, headers, signal: AbortSignal.timeout(30e3), body: method === "GET" ? undefined : form });
      j = await r.json();
    } catch {
      throw new IGError("No clear answer from Instagram");
    }
    if (j.error) throw new IGError(j.error.error_user_msg || j.error.message, j.error.code);
    return j;
  }

  // ---------- timer
  async woke(status) {
    const ok = status >= 200 && status < 300, now = Date.now(), w = this.get("wake", { fails: 0 });
    this.set("wake", { ok, status, at: now, fails: ok ? 0 : w.fails + 1 });
    const quiet = now - this.get("synced", now) > 60 * MINUTE; // started, but no sign of life
    if ((!ok && w.fails >= 5) || quiet) await this.warn(quiet && ok
      ? "⚠️ The GitHub robot is started every 5 minutes, but it has not finished a run for over an hour. Posts may be late. Please ask Claude to look at the newest run."
      : `⚠️ I could not start the GitHub robot for 30 minutes (code ${status}). Posts will not go out. Please run the setup command again${status === 401 || status === 403 ? " and make a new GitHub key" : ""}.`);
  }
  /** Straight to the owner's Telegram, at most once in 12 hours. */
  async warn(text) {
    const me = this.get("me");
    if (!me?.tg || Date.now() - this.get("warned", 0) < DAY / 2) return;
    this.set("warned", Date.now());
    try {
      await fetch(`${this.env.TG_API || "https://api.telegram.org"}/bot${me.tg}/sendMessage`, {
        method: "POST", body: new URLSearchParams({ chat_id: me.owner, text }), signal: AbortSignal.timeout(20e3) });
    } catch {}
  }

  // ---------- from the GitHub robot, every few minutes
  async sync(me) {
    if (this.get("me")?.since !== me.since) { // the owner sent "replies on" again: start fresh, no waiting
      this.sql.exec("DELETE FROM memo WHERE k IN ('dm_off', 'pause')");
      await this.ctx.storage.deleteAlarm();
    }
    this.set("me", me);
    this.set("synced", Date.now());
    this.sql.exec("DELETE FROM memo WHERE k = 'warned'");
    if (!this.on()) this.sql.exec("DELETE FROM todo");
    const old = Date.now() - 10 * DAY;
    this.sql.exec("DELETE FROM seen WHERE at < ?", old);
    this.sql.exec("DELETE FROM people WHERE at < ?", old);
    if (this.sql.exec("SELECT COUNT(*) AS n FROM memo WHERE k LIKE 'post_%'").one().n > 200) this.sql.exec("DELETE FROM memo WHERE k LIKE 'post_%'");
    if (this.count("todo") && !(await this.ctx.storage.getAlarm())) await this.ctx.storage.setAlarm(Date.now());
    const out = {
      alerts: this.sql.exec("SELECT text FROM alerts ORDER BY n LIMIT 20").toArray().map((r) => r.text),
      buy: this.get("sent_buy", 0), god: this.get("sent_god", 0), lost: this.get("lost", 0), waiting: this.count("todo"),
      last: this.get("last"), wake: this.get("wake"), stopped: Boolean(me.on) && this.get("stopped") === me.since,
    };
    this.sql.exec("DELETE FROM alerts WHERE n IN (SELECT n FROM alerts ORDER BY n LIMIT 20)");
    this.sql.exec("DELETE FROM memo WHERE k IN ('sent_buy', 'sent_god', 'lost')");
    return out;
  }

  /** The GitHub robot asks before it answers, so one comment never gets two replies. */
  async claim(list, limit) {
    const yes = [], no = [];
    for (const c of list) {
      if (this.sql.exec("SELECT 1 FROM seen WHERE id = ?", c.id).toArray().length) {
        no.push(c.id);
        continue;
      }
      if (c.kind !== "owner" && yes.length >= limit) continue;
      this.first("seen", "id", c.id);
      (c.kind === "owner" || this.first("people", "who", c.who) ? yes : no).push(c.id);
    }
    return { yes, no };
  }
  /** Claimed but not sent, because Instagram said to slow down. */
  async release(list) {
    for (const c of list) {
      this.sql.exec("DELETE FROM seen WHERE id = ?", c.id);
      this.sql.exec("DELETE FROM people WHERE who = ?", c.who);
    }
    return {};
  }
}
