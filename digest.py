#!/usr/bin/env python3
"""Daily AI industry digest -> GitHub Issue. Stdlib only."""
import argparse
import datetime as dt
import email.utils
import gzip
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from html import unescape

UA = "Mozilla/5.0 (compatible; ai-digest/1.0; personal daily digest)"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# (section, name, url, lookback_hours, weight)
FEEDS = [
    ("research", "arXiv cs.AI", "https://rss.arxiv.org/rss/cs.AI", 48, 1),
    ("research", "arXiv cs.LG", "https://rss.arxiv.org/rss/cs.LG", 48, 1),
    ("research", "arXiv cs.CL", "https://rss.arxiv.org/rss/cs.CL", 48, 1),
    ("research", "OpenAI", "https://openai.com/news/rss.xml", 96, 4),
    ("research", "Google DeepMind", "https://deepmind.google/blog/rss.xml", 96, 4),
    ("research", "Hugging Face", "https://huggingface.co/blog/feed.xml", 72, 3),
    ("industry", "TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", 48, 2),
    ("industry", "The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", 48, 2),
    ("community", "r/MachineLearning", "https://www.reddit.com/r/MachineLearning/top/.rss?t=day", 36, 0),
    ("community", "r/LocalLLaMA", "https://www.reddit.com/r/LocalLLaMA/top/.rss?t=day", 36, 0),
    ("jobs", "r/cscareerquestions", "https://www.reddit.com/r/cscareerquestions/top/.rss?t=day", 36, 0),
]

SECTIONS = [
    ("research", "Models & Research", 5),
    ("industry", "Industry & Funding", 6),
    ("jobs", "Jobs & Hiring", 4),
    ("community", "Community & Engineering", 6),
]

KEYWORD_RES = [re.compile(p, re.I) for p in (
    r"\bagents?\b|\bagentic\b",
    r"\b(gpt|claude|gemini|llama|qwen|deepseek|mistral|grok|copilot|chatgpt|frontier|open[- ]weights?|model release)\b",
    r"\breasoning\b|\bbenchmark\w*\b|\bpaper\b|\bbreakthrough\b|\bstate[- ]of[- ]the[- ]art\b|\bsota\b",
    r"\b(raises?|raised|funding|valuation|series [a-e]|ipo|acquires?|acquired|investment|investors?)\b",
    r"\b(hir(e|es|ing)|layoffs?|jobs?|internships?|salar(y|ies)|recruit\w*|talent)\b",
    r"\b(regulat\w*|policy|legislation|lawsuit|sue[sd]?|copyright|safety|ban(ned|s)?)\b",
    r"\b(gpu|tpu|nvidia|datacenter|data center|inference|chips?|compute)\b",
)]

AI_RE = re.compile(
    r"\b(AI|A\.I\.|AGI|LLMs?|GPT[\w.-]*|OpenAI|Anthropic|Claude|Gemini|DeepSeek|Llama|Mistral|Qwen|Grok|"
    r"Copilot|ChatGPT|machine learning|deep learning|neural|transformers?|RAG|fine-?tun\w*|Hugging Face|"
    r"diffusion|multimodal|generative|agentic|AI agents?|AI safety|alignment)\b", re.I)
JOBS_RE = re.compile(
    r"\b(hir(e|es|ing)|jobs?|layoffs?|laid off|internships?|salar(y|ies)|recruit\w*|resume|interview\w*|"
    r"FAANG|big tech|offers?|careers?)\b", re.I)


# ---------- fetch + parse ----------

def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
        enc = (r.headers.get("Content-Encoding") or "").lower()
    if data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    if enc == "deflate":
        return zlib.decompress(data)
    return data


def clean_text(s, limit=240):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", unescape(s)).strip()
    return s[:limit]


def parse_date(s):
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def _text(node, *names):
    for n in names:
        el = node.find("{*}" + n)
        if el is not None and el.text and el.text.strip():
            return el.text.strip()
    return ""


def _link(node):
    links = node.findall("{*}link")
    for el in links:
        if el.text and el.text.strip().startswith("http"):
            return el.text.strip()
    for el in links:
        if el.get("href") and el.get("rel", "alternate") == "alternate":
            return el.get("href").strip()
    return ""


def parse_feed(data):
    root = ET.fromstring(data)
    nodes = root.findall(".//item") or root.findall(".//{*}entry")
    out = []
    for n in nodes:
        out.append({
            "title": clean_text(_text(n, "title"), 300),
            "link": _link(n),
            "ts": parse_date(_text(n, "published", "pubDate", "updated", "date")),
            "summary": clean_text(_text(n, "description", "summary", "encoded", "content")),
        })
    return out


# ---------- rank + select ----------

def mk_item(section, source, group, title, link, summary, ts, now, hours, weight):
    age = max(0.0, (now - ts).total_seconds() / 3600)
    hits = sum(1 for rx in KEYWORD_RES if rx.search(title))
    score = weight + 8 * (1 - min(age, hours) / hours) + 3 * hits
    return dict(section=section, source=source, group=group, title=title, link=link,
                summary=summary, ts=ts, score=score)


def fetch_feed(section, name, url, hours, weight, now):
    try:
        entries = parse_feed(_get(url))
    except Exception as e:
        print(f"skip feed {name}: {e}", file=sys.stderr)
        return []
    group = "arXiv" if name.startswith("arXiv") else name
    out = []
    for e in entries:
        ts, title, link = e["ts"], e["title"], e["link"]
        if not (ts and title and link):
            continue
        age = (now - ts).total_seconds() / 3600
        if age < -1 or age > hours:
            continue
        if section == "jobs" and not (JOBS_RE.search(title) or AI_RE.search(title)):
            continue
        out.append(mk_item(section, name, group, title, link, e["summary"], ts, now, hours, weight))
    return out


def fetch_hn(now):
    items, since = [], int(now.timestamp() - 24 * 3600)
    url = ("https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=100"
           f"&numericFilters=created_at_i%3E{since},points%3E30")
    try:
        hits = json.loads(_get(url))["hits"]
    except Exception as e:
        print(f"skip HN stories: {e}", file=sys.stderr)
        hits = []
    for h in hits:
        title = (h.get("title") or "").strip()
        section = "jobs" if JOBS_RE.search(title) else "community" if AI_RE.search(title) else None
        ts = parse_date(h.get("created_at"))
        if not section or not ts:
            continue
        link = h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"
        it = mk_item(section, "Hacker News", "Hacker News", title, link, "", ts, now, 24, 0)
        it["score"] += min(h.get("points") or 0, 600) / 25 + min(h.get("num_comments") or 0, 300) / 30
        items.append(it)
    try:
        hits = json.loads(_get(
            "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=20"))["hits"]
    except Exception as e:
        print(f"skip HN hiring thread: {e}", file=sys.stderr)
        hits = []
    for h in hits:
        title = (h.get("title") or "").strip()
        ts = parse_date(h.get("created_at"))
        if not title.lower().startswith("ask hn: who is hiring?") or not ts:
            continue
        if (now - ts).total_seconds() > 35 * 86400:
            break
        it = mk_item("jobs", "Hacker News", "Hacker News", title,
                     f"https://news.ycombinator.com/item?id={h['objectID']}", "", ts, now, 840, 5)
        it["score"] += 10
        items.append(it)
        break
    return items


def collect(now):
    out = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_feed, *f, now) for f in FEEDS] + [ex.submit(fetch_hn, now)]
        for f in futs:
            out += f.result()
    return out


def norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def norm_url(u):
    p = urllib.parse.urlsplit(u)
    return p.netloc.lower().removeprefix("www.") + p.path.rstrip("/")


def dedupe(items):
    seen, out = set(), []
    for it in sorted(items, key=lambda x: -x["score"]):
        keys = (norm_url(it["link"]), norm_title(it["title"]))
        if any(k in seen for k in keys):
            continue
        seen.update(keys)
        out.append(it)
    return out


def select(items):
    out = []
    for key, _, limit in SECTIONS:
        picked, per_source = [], {}
        for it in sorted((i for i in items if i["section"] == key), key=lambda x: -x["score"]):
            if len(picked) >= limit:
                break
            if per_source.get(it["group"], 0) >= 3:
                continue
            picked.append(it)
            per_source[it["group"]] = per_source.get(it["group"], 0) + 1
        out += picked
    return out


# ---------- summarize ----------

def clean_summary(obj):
    if not isinstance(obj, dict):
        raise ValueError("summary is not an object")
    grab = lambda k: [clean_text(str(x), 300) for x in obj.get(k, []) if str(x).strip()][:5]
    what, why = grab("what_happened"), grab("why_it_matters")
    if not what:
        raise ValueError("empty what_happened")
    raw = obj.get("section_leads") if isinstance(obj.get("section_leads"), dict) else {}
    leads = {k: clean_text(str(v), 300) for k, v in raw.items()
             if k in ("research", "industry", "jobs", "community") and str(v).strip()}
    return {"what_happened": what, "why_it_matters": why, "section_leads": leads,
            "hiring_signal": clean_text(str(obj.get("hiring_signal", "")), 300)}


LLM_SYSTEM = (
    "You write a tight daily AI industry digest for an AIML undergraduate in India who wants to land "
    "internships and jobs. You summarize only the numbered items given. No hype, no filler, no markdown."
)


def llm_summary(items, now, api_key, model):
    listing = "\n".join(
        f"[{i}] {it['section']} | {it['title']} | {it['source']}, {age_label(it['ts'], now)}"
        + (f"\n    {it['summary'][:180]}" if it.get("summary") else "")
        for i, it in enumerate(items, 1)
    )
    prompt = f"""Today is {now.astimezone(IST):%A, %d %B %Y}. Ranked items:

{listing}

Return JSON with exactly these keys:
- "what_happened": 5 bullets (<=18 words each) on the biggest concrete shifts in models, research and industry. Mention names and numbers.
- "why_it_matters": 5 bullets (<=18 words each) for an AIML student: which skill, tool, role or technology is becoming valuable and what to do about it. No generic advice.
- "section_leads": object with keys "research", "industry", "jobs", "community"; each one sentence (<=20 words) capturing that section's pulse from its items only.
- "hiring_signal": one sentence (<=25 words) on roles, skills, hiring or layoffs visible in the items, or "No clear hiring signal today".
Use only facts present in the items. Plain text, no markdown, no emojis."""
    body = {
        "systemInstruction": {"parts": [{"text": LLM_SYSTEM}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3, "maxOutputTokens": 2048},
    }
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key, "User-Agent": UA},
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        data = json.load(r)
    text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in model reply")
    return clean_summary(json.loads(m.group(0)))


# ---------- output ----------

def age_label(ts, now):
    h = max(0.0, (now - ts).total_seconds() / 3600)
    if h < 1:
        return f"{int(h * 60)}m ago"
    return f"{int(h)}h ago" if h < 48 else f"{int(h / 24)}d ago"


def compose(items, summary, now):
    today = now.astimezone(IST)
    n_sources = len({it["source"] for it in items})
    lines = [f"# AI Digest — {today:%a, %d %b %Y}", "",
             f"> 5-min read · {len(items)} items from {n_sources} sources · {today:%H:%M} IST", ""]
    if summary:
        lines += ["## What happened", ""] + [f"- {b}" for b in summary["what_happened"]] + [""]
        if summary["why_it_matters"]:
            lines += ["## Why it matters for you", ""] + [f"- {b}" for b in summary["why_it_matters"]] + [""]
    else:
        top = sorted((i for i in items if i["section"] != "jobs"), key=lambda x: -x["score"])[:5]
        lines += ["## Top 5 today", ""]
        lines += [f"- [{it['title']}]({it['link']}) — {it['source']}" for it in top]
        lines += ["", "_LLM summary unavailable today — headlines ranked by recency + engagement._", ""]
    leads = (summary or {}).get("section_leads", {})
    for key, title, _ in SECTIONS:
        group = [it for it in items if it["section"] == key]
        if not group:
            continue
        lines += [f"## {title}", ""]
        if key == "jobs" and summary and summary.get("hiring_signal"):
            lines += [f"**Hiring signal:** {summary['hiring_signal']}", ""]
        if leads.get(key):
            lines += [f"*{leads[key]}*", ""]
        lines += [f"- [{it['title']}]({it['link']}) — {it['source']} · {age_label(it['ts'], now)}"
                  for it in group]
        lines += [""]
    lines += ["---", "<sub>Ranked by recency + engagement + keywords.</sub>"]
    return "\n".join(lines) + "\n"


def post_issue(title, search, body):
    r = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--search", search, "--json", "title,url", "--limit", "20"],
        capture_output=True, text=True)
    if r.returncode == 0:
        for row in json.loads(r.stdout or "[]"):
            if row.get("title", "").strip() == title:
                print(f"Already posted: {row['url']}")
                return
    else:
        print(r.stderr.strip(), file=sys.stderr)
    r = subprocess.run(["gh", "issue", "create", "--title", title, "--body-file", "-"],
                       input=body, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"gh issue create failed: {r.stderr.strip()}")
    print(r.stdout.strip())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print the digest instead of opening an issue")
    args = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc)
    items = select(dedupe(collect(now)))
    if len(items) < 3:
        sys.exit("Not enough items fetched; feeds may be down.")

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    models = list(dict.fromkeys(m.strip() for m in (
        os.environ.get("GEMINI_MODEL", ""), "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-flash-latest"
    ) if m.strip()))
    summary = None
    if key:
        for model in models:
            try:
                summary = llm_summary(items, now, key, model)
                print(f"Summary by {model}")
                break
            except Exception as e:
                print(f"LLM failed with {model}: {e}", file=sys.stderr)
    else:
        print("No GEMINI_API_KEY, using fallback summary", file=sys.stderr)

    body = compose(items, summary, now)
    day = f"{now.astimezone(IST):%Y-%m-%d}"
    if args.dry_run:
        print(body)
        return
    post_issue(f"AI Digest — {day}", f"AI Digest {day} in:title", body)


if __name__ == "__main__":
    main()
