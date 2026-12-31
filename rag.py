"""PDF index and chat answers, with no LLM: finds and quotes the best sentences from your PDFs."""
import logging
import math
import os
import re
import threading
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

log = logging.getLogger("rag")

BASE = Path(__file__).parent
DOCS_DIR = BASE / "docs"  # PDFs committed to the repo: always available
DATA_DIR = Path(os.getenv("DATA_DIR", BASE / "data"))  # PDFs uploaded in the browser
UPLOAD_DIR = DATA_DIR / "uploads"

STOP = set("a an and are as at be been by can could did do does for from had has have how i in is it its "
           "me my of on or our should so tell than that the their them then there these they this those to "
           "was we were what when where which who why will with would you your about explain define meaning "
           "mean important importance matter give please some any more also pdf document file say says".split())

# Words treated as the same thing. Add your own here.
SYNONYMS = [("seo", "search engine optimisation", "search engine optimization"),
            ("serp", "search engine results page", "search results"),
            ("backlink", "inbound link"), ("ctr", "click through rate"),
            ("cwv", "core web vitals"), ("geo", "generative engine optimisation"),
            ("aeo", "answer engine optimisation"),
            ("eeat", "e-e-a-t", "experience expertise authoritativeness"),
            ("optimise", "optimize"), ("optimisation", "optimization")]


def stem(w):
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    for end in ("ing", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3 and not w.endswith("ss"):
            w = w[:-len(end)]
            break
    return w[:-1] if len(w) > 3 and w.endswith("e") else w


def tokens(text):
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP]


# ---------------------------------------------------------------- PDF -> sentences
BULLET = re.compile(r"^\s*(?:[•●▪■◦‣➤✓·*\-–]|\d{1,2}[.)])\s+")


def split_page(text):
    """Returns (heading, sentence) pairs, re-joining lines that the PDF wrapped."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text.replace("\x00", ""))
    blocks, current, heading = [], "", ""

    def flush():
        nonlocal current
        if current:
            blocks.append((heading, current))
        current = ""

    for raw in text.split("\n"):
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            flush()
        elif BULLET.match(line):
            flush()
            current = BULLET.sub("", line)
        elif (len(line) < 60 and line[0].isupper() and not re.search(r"[.,;:!]$", line)
              and (not current or current[-1] in ".!?:")):
            flush()
            heading = line
        else:
            current = f"{current} {line}".strip()
    flush()

    out = []
    for head, block in blocks:
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“(])", block):
            if len(s) > 15:
                out.append((head, s[:600]))
    return out


# ---------------------------------------------------------------- index
class Index:
    def __init__(self):
        self.docs = {}
        self.lock = threading.RLock()
        self.work = threading.Lock()  # one PDF at a time: keeps memory low

    def add(self, path, permanent=False):
        path = Path(path)
        doc = {"name": path.name, "path": path, "permanent": permanent, "status": "reading",
               "error": None, "pages": 0, "sents": []}
        with self.lock:
            self.docs[path.name] = doc
        threading.Thread(target=self._build, args=(doc,), daemon=True).start()

    def _build(self, doc):
        with self.work:
            try:
                reader = PdfReader(str(doc["path"]))
                if reader.is_encrypted and not reader.decrypt(""):
                    raise ValueError("This PDF is password-protected.")
                sents = []
                for n, page in enumerate(reader.pages, 1):
                    for head, s in split_page(page.extract_text() or ""):
                        sents.append({"doc": doc["name"], "page": n, "head": head, "text": s,
                                      "tok": set(tokens(s)), "htok": set(tokens(head))})
                if not sents:
                    raise ValueError("No text found. This looks like a scanned PDF, so run OCR on it first.")
                with self.lock:
                    doc.update(pages=len(reader.pages), sents=sents, status="ready")
            except Exception as e:
                log.exception("Could not read %s", doc["name"])
                msg = str(e) if isinstance(e, ValueError) else "Could not read this PDF."
                with self.lock:
                    doc.update(status="error", error=msg)

    def remove(self, name):
        with self.lock:
            doc = self.docs.get(name)
            if not doc or doc["permanent"]:
                return False
            del self.docs[name]
        doc["path"].unlink(missing_ok=True)
        return True

    def listing(self):
        with self.lock:
            return [{k: d[k] for k in ("name", "pages", "status", "error", "permanent")}
                    for d in self.docs.values()]

    def sentences(self):
        with self.lock:
            return [s for d in self.docs.values() if d["status"] == "ready" for s in d["sents"]]


index = Index()


def load_all():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(UPLOAD_DIR.glob("*.pdf")):
        index.add(p)
    for p in sorted(DOCS_DIR.glob("*.pdf")):
        index.add(p, permanent=True)


# ---------------------------------------------------------------- answering
def reply(text, hits=(), sents=()):
    sources = {}
    for i in hits:
        s = sents[i]
        key = (s["doc"], s["page"])
        if key not in sources:
            near = [x["text"] for x in sents[max(i - 2, 0):i + 3] if (x["doc"], x["page"]) == key]
            sources[key] = " ".join(near)
    return {"answer": text,
            "sources": [{"doc": d, "page": p, "text": t} for (d, p), t in sources.items()]}


def cite(s):
    return f"{s['text']} [{s['doc']}, p. {s['page']}]"


def summary(sents, question):
    named = [s for s in sents if Path(s["doc"]).stem.lower() in question.lower()]
    pool = named or sents
    freq = Counter(t for s in pool for t in s["tok"])
    ranked = sorted((i for i, s in enumerate(sents) if s in pool and 8 <= len(s["text"].split()) <= 45),
                    key=lambda i: -sum(freq[t] for t in sents[i]["tok"]) / (len(sents[i]["tok"]) + 3))[:6]
    if not ranked:
        return reply("There isn't enough running text to summarise.")
    return reply("Key points:\n\n" + "\n".join(f"- {cite(sents[i])}" for i in sorted(ranked)), ranked, sents)


def answer(question, history):
    q = question.lower().strip(" !.?")
    if re.fullmatch(r"(hi|hii+|hello|hey|namaste|good (morning|afternoon|evening))( there)?", q):
        return reply("Hi! Ask me anything about your PDFs, or type **summary**.")
    if re.fullmatch(r"(ok |okay )?(thanks|thank you|thx)( so much)?", q):
        return reply("You're welcome. Ask me another question whenever you like.")

    sents = index.sentences()
    if re.search(r"\b(summar\w+|key points|overview)\b", q):
        return summary(sents, question)

    # Follow-ups such as "tell me more" or "why is it important" reuse the previous topic
    previous = [m["content"] for m in history if m["role"] == "user"]
    more = bool(re.fullmatch(r"(tell me |show me |explain )?more( (about )?(it|this|that))?", q))
    terms = set(tokens(question)) - ({stem("more"), stem("show")} if more else set())
    if previous and (more or not terms or re.search(r"\b(it|its|they|them|this|that|these)\b", q)):
        for old in reversed(previous):
            if set(tokens(old)):
                terms |= set(tokens(old))
                q += " " + old.lower()
                break
    if not terms:
        return reply("Please include a topic, for example: *What is a canonical tag?*")

    groups = {t: {t} for t in terms}  # each query word, plus its synonyms
    for group in SYNONYMS:
        if any(re.search(rf"\b{re.escape(p)}s?\b", q) for p in group):
            alt = set().union(*(tokens(p) for p in group))
            for t in terms & alt:
                groups[t] |= alt

    n = len(sents)
    idf = {t: math.log(1 + n / (1 + sum(1 for s in sents if s["tok"] & g))) for t, g in groups.items()}
    total = sum(idf.values())
    subject = re.match(r"(?:what\s+(?:is|are)|define|meaning of)\s+(?:an?\s+|the\s+)?(.+)", q)

    scored = []
    for i, s in enumerate(sents):
        near = set()
        for x in sents[max(i - 1, 0):i + 2]:
            if x["doc"] == s["doc"]:
                near |= x["tok"]
        own = sum(idf[t] for t, g in groups.items() if s["tok"] & g)
        head = sum(idf[t] for t, g in groups.items() if s["htok"] & g)
        ctx = sum(idf[t] for t, g in groups.items() if near & g)
        covered = sum(idf[t] for t, g in groups.items() if (s["tok"] | s["htok"] | near) & g)
        if covered / total < 0.6 or not (own or head):
            continue
        score = own + 0.6 * head + 0.3 * ctx
        score /= 1 + 0.004 * max(len(s["tok"]) - 25, 0)
        if subject and re.search(rf"\b{re.escape(subject[1])}s?\b[^.]{{0,30}}?\b(is|are|means|refers to)\b",
                                 s["text"].lower()):
            score += total
        scored.append((score, i))
    scored.sort(key=lambda x: (-x[0], x[1]))

    if not scored:
        return reply("I couldn't find that in your PDFs. Try different words, using terms the document uses.")

    best = scored[0][0]
    ranked, used = [], set()
    for score, i in scored:
        if score < best * 0.5:
            break
        if sents[i]["text"].lower() not in used:
            used.add(sents[i]["text"].lower())
            ranked.append(i)
    if more:
        ranked = ranked[4:] or ranked

    # Lead with the best sentence (and the one after it), then supporting points
    first = ranked[0]
    picked, lead = [first], cite(sents[first])
    nxt = first + 1
    if nxt < n and (sents[nxt]["doc"], sents[nxt]["page"], sents[nxt]["head"]) == \
            (sents[first]["doc"], sents[first]["page"], sents[first]["head"]):
        lead = f"{sents[first]['text']} {cite(sents[nxt])}"
        picked.append(nxt)
    rest = [i for i in ranked[1:] if i not in picked][:3]
    if rest:
        lead += "\n\n**Also in your PDFs:**\n" + "\n".join(f"- {cite(sents[i])}" for i in rest)
    return reply(lead, picked + rest, sents)
