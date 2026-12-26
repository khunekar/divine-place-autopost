"""Writes worker/rules.json from the Python lists, so both robots always follow the same rules."""
import json
from pathlib import Path

import classify as c

HERE = Path(__file__).parent
W = r"\p{L}\p{N}_"


def js(p):
    """JavaScript only knows English letters in \\b and \\w, so these are spelled out."""
    out, i, inside = "", 0, False
    s = p.pattern
    while i < len(s):
        two = s[i:i + 2]
        if two == r"\b":
            out += f"(?:(?<=[{W}])(?![{W}])|(?<![{W}])(?=[{W}]))"
        elif two == r"\w":
            out += W if inside else f"[{W}]"
        elif s[i] == "\\":
            out += two
        else:
            inside = s[i] == "[" or (inside and s[i] != "]")
            out += s[i]
            i -= 1
        i += 2
    return out


def write():
    cfg = json.loads((HERE / "config.json").read_text("utf-8"))
    names = ("PREFIX", "SPAM", "CARE", "COMPLAINT", "QUALITY", "BUY", "DETAIL", "PRAISE", "PRAYER", "NOT_BUY")
    (HERE / "worker" / "rules.json").write_text(json.dumps({
        "re": {n: js(getattr(c, n)) for n in names}, "names": c.NAME, "joined": c.JOINED,
        "replies": {k: v["replies"] for k, v in c.GODS.items()},
        "say": json.loads((HERE / "buyer_replies.json").read_text("utf-8")),
        "link": cfg["store_link"], "version": cfg["graph_version"]}, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    write()
