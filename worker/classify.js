// The same decisions as classify.py. The word lists come from rules.json, made by rules.py.
export function make(R) {
  const re = Object.fromEntries(Object.entries(R.re).map(([k, v]) => [k, new RegExp(v, "u")]));
  const NAME = new Map(Object.entries(R.names));
  const SOUTH = [...NAME].filter(([n]) => n[0] >= "\u0b00");

  const tidy = (t) =>
    t.normalize("NFKC").toLowerCase().replaceAll("’", "'").replace(/@[\p{L}\p{N}_.]+/gu, " ")
      .replaceAll("#", " ").replaceAll("_", " ").replace(/([a-z])\1{2,}/g, "$1").split(/\s+/u).filter(Boolean).join(" ");
  const words = (t) => t.match(/[a-z0-9\u0900-\u0dff]+/g) || [];

  function godOf(t, postGod) {
    const w = words(t);
    if (w.includes("khatu") || w.includes("sai")) return null;
    const s = " " + w.join(" ");
    for (const [p, k] of Object.entries(R.joined)) if (s.includes(" " + p)) return k;
    const found = [];
    for (const x of w) {
      const y = x.replace(re.PREFIX, "");
      let k = NAME.get(x) || NAME.get(y) || (y.endsWith("ji") ? NAME.get(y.slice(0, -2)) : null);
      if (!k && x[0] >= "\u0b00") k = SOUTH.find(([n]) => x.startsWith(n))?.[1];
      if (k) found.push(x === "balaji" && postGod === "hanuman" ? "hanuman" : k);
    }
    return found.includes(postGod) ? postGod : found[0] || null;
  }

  function classify(raw, postGod = null) {
    const t = tidy(raw), w = words(t);
    if (!w.length) return ["skip", "no words"];
    if (re.SPAM.test(t)) return ["skip", "spam"];
    if (re.CARE.test(t)) return ["owner", "needs a personal reply"];
    if (re.QUALITY.test(t)) return ["buy", true];
    if (re.COMPLAINT.test(t)) return ["owner", "complaint or worry"];
    const buy = re.BUY.test(t) || (re.DETAIL.test(t) && !re.PRAISE.test(t) && w.length <= 6);
    if (buy && !re.NOT_BUY.test(t) && !re.PRAYER.test(t)) return ["buy", false];
    if (w.length > 30) return ["owner", "long message"];
    if (t.includes("?")) return ["owner", "question"];
    const k = godOf(t, postGod);
    return k ? ["god", k] : ["skip", "no god name"];
  }

  const captionGod = (caption) => words(tidy(caption || "")).map((x) => NAME.get(x)).find(Boolean) || null;
  return { classify, captionGod };
}
