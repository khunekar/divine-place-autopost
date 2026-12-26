"""Decides what a comment is: ("buy", needs_owner) / ("god", key) / ("owner", why) / ("skip", why)."""
import json, re, unicodedata
from pathlib import Path

GODS = json.loads((Path(__file__).parent / "gods.json").read_text("utf-8"))
NAME = {n: k for k, v in GODS.items() for n in v["names"]}
SOUTH = {n: k for n, k in NAME.items() if n[0] >= "\u0b00"}   # these scripts add endings to names
PREFIX = re.compile(r"^(?:jai|jay|jaya|shri|shree|sri|shre|om|lord|maa)+(?=\w{3})")

SPAM = re.compile(r"https?://|www\.|\bcheck (?:your |ur |my |the |out )*(?:dm|inbox)\b|\bdm (?:us|for|to)\b|\bpromot|\bcollab|"
                  r"\bfollow (?:me|back|us)\b|\bfollowers\b|\bfollow for follow\b|vashikaran|\bloan\b|\bcrypto\b|\bastrolog")
CARE = re.compile(r"\b(?:died|death|dead|passed away|hospital|cancer|surgery|accident|suicide|depress\w*|kill|rip|icu|sick|ill|"
                  r"bimar|beemar|madad|help me|please help|pls help|om shanti|pray for)\b|बीमार|अस्पताल|मदद|मृत्यु|ॐ शांति")
COMPLAINT = re.compile(r"\b(?:scam\w*|fraud|cheat\w*|refund|not received|didn'?t (?:get|receive)|worst|bad|wrong|fake|disrespect\w*|"
                       r"insult\w*|shame\w*|stop|ai|a\.i|chatgpt|copyright|stolen|report)\b|धोखा|नकली|गलत")
QUALITY = re.compile(r"\b(?:is|are) (?:this|it|that|these|they) .*\b(?:original|pure|certified|real|genuine|brass|ai|fake)\b|"
                     r"^(?:original|pure|certified|genuine|real)\s*(?:or (?:fake|not)\s*)?\?|\boriginal (?:hai|he)\b|\b(?:what|which) (?:is the )?(?:size|material|height|weight)\b|"
                     r"^(?:size|material|height|weight)\b|\bcod\b|cash on delivery|\bwhats ?app\b|\b(?:contact|phone|mobile) (?:no|number)\b|"
                     r"\bdo you (?:deliver|ship)\b|\bdeliver(?:y|ed)?\b.*\?|\bshipping\b")
BUY = re.compile(r"\b(?:links?|price?|prices|prize|pp|cost|rate|buy|buying|order|purchase|info|available|availble|avilable|interested|"
                 r"in stock|kimat|keemat|kimmat|daam|kharid\w*|khareed\w*)\b|"
                 r"\bhow much\b|\bhow (?:to|can i|do i|can we) (?:buy|get|order|purchase)\b|\bwhere (?:to|can i|do i) (?:buy|get)\b|"
                 r"\b(?:i )?(?:want|need) (?:this|it|one|to buy|murti|idol|the (?:idol|murti|link))\b|\bbook (?:one|it|this)\b|"
                 r"^dm(?: me| pls| plz| please)?$|\bdm me\b|^kitn[aei]$|\bkitn[aei] (?:ka|ki|ke|rs|rupay\w*|rupe\w*|paisa|paise)\b|"
                 r"\b(?:yeh?|ye|mujhe|mujko|muje|murti|idol|link) (?:\w+ )?(?:chahiye|chaiye|chahie)\b|\bkaha(?:n)? (?:se )?mil\w*|"
                 r"लिंक|कीमत|क़ीमत|दाम|प्राइस|रेट|खरीद|कितने (?:का|की|के)|(?:मुझे|यह|ये|मूर्ति) (?:\S+ )?चाहिए|कहां मिल|कहाँ मिल")
DETAIL = re.compile(r"\bdetails?\b")
PRAISE = re.compile(r"\b(?:nice|beautiful|amazing|great|lovely|wow|love|awesome|superb|every|such|stunning)\b")
PRAYER = re.compile(r"ashirw?a+d|aashirw?a+d|kripa|krupa|blessing|darshan|shanti|आशीर्वाद|कृपा|दर्शन|शांति")
NOT_BUY = re.compile(r"\b(?:priceless|no price|can'?t buy|cannot buy|law and order|in order to|at any cost)\b")


def tidy(t):
    t = unicodedata.normalize("NFKC", t).lower().replace("’", "'")
    t = re.sub(r"@[\w.]+", " ", t).replace("#", " ").replace("_", " ")
    t = re.sub(r"([a-z])\1{2,}", r"\1", t)
    return " ".join(t.split())


def words(t):
    return re.findall(r"[a-z0-9\u0900-\u0dff]+", t)


def god_of(t, post_god=None):
    found, w = [], words(t)
    if "khatu" in w or "sai" in w:
        return None
    joined = {"mata di": "durga", "mata rani": "durga", "sankat mochan": "hanuman", "surya narayan": "surya",
              "satya narayan": "vishnu", "lakshmi narasimha": "narasimha", "laxmi narasimha": "narasimha",
              "saravana bhava": "murugan", "माता दी": "durga", "मां काली": "kali", "ram krishna hari": "vitthala",
              "hari vitthal": "vitthala", "lakshmi narayan": "vishnu", "laxmi narayan": "vishnu"}
    s = " ".join(w)
    for p, k in joined.items():
        if re.search(rf"(?:^| ){p}", s):
            return k
    for x in w:
        y = PREFIX.sub("", x)
        k = NAME.get(x) or NAME.get(y) or (NAME.get(y[:-2]) if y.endswith("ji") else None)
        if not k and x[0] >= "\u0b00":
            k = next((v for n, v in SOUTH.items() if x.startswith(n)), None)
        if k:
            if x == "balaji" and post_god == "hanuman":
                k = "hanuman"
            found.append(k)
    if not found:
        return None
    return post_god if post_god in found else found[0]


def classify(raw, post_god=None):
    t = tidy(raw)
    w = words(t)
    if not w:
        return "skip", "no words"
    if SPAM.search(t):
        return "skip", "spam"
    if CARE.search(t):
        return "owner", "needs a personal reply"
    if QUALITY.search(t):
        return "buy", True
    if COMPLAINT.search(t):
        return "owner", "complaint or worry"
    buy = BUY.search(t) or (DETAIL.search(t) and not PRAISE.search(t) and len(w) <= 6)
    if buy and not NOT_BUY.search(t) and not PRAYER.search(t):
        return "buy", False
    if len(w) > 30:
        return "owner", "long message"
    if "?" in t:
        return "owner", "question"
    k = god_of(t, post_god)
    return ("god", k) if k else ("skip", "no god name")
