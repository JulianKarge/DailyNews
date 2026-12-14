#!/usr/bin/env python3
"""Collect candidate stories for the daily digest from a fixed list of sources.

Research helper for the news agent. Read-only: it fetches the feeds and
changelog pages listed in scripts/sources.json, keeps what was published in
the last few days, removes what the digest already covered, scores the rest
for a German small or mid-sized business audience, groups the same story
across outlets, and prints a ranked list.

Usage:
    python3 scripts/collect_candidates.py --days 3
    python3 scripts/collect_candidates.py --days 5 --top 60
    python3 scripts/collect_candidates.py --date 2026-12-10 --days 3
    python3 scripts/collect_candidates.py --json
    python3 scripts/collect_candidates.py --health     (one line per source)

Standard library only. One broken source never stops the run; every source
that failed is listed at the end. The list is a starting point: the agent
still opens every page it wants to cite.
"""

import argparse
import bisect
import datetime as dt
import email.utils
import gzip
import html
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DAYS = ROOT / "data" / "api" / "days"
SOURCES = Path(__file__).resolve().parent / "sources.json"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FETCH_TIMEOUT = 12          # seconds per request
TOTAL_BUDGET = 40           # seconds for all sources together
MAX_BYTES = 8_000_000
COVERED_FILES = 21          # past day files whose titles and URLs are dropped outright
COVERED_DAYS = 21           # look-alike warning: only against days this recent

# ------------------------------------------------------- what counts as news

# A source marked "require_ai" only contributes entries that mention AI or
# one of the tools below.
AI_GATE = re.compile(
    r"\b(KI|AI|A\.I\.)\b|"
    r"(?i:k[üu]nstliche[rn]?\s+intelligenz|artificial intelligence|\bgpt\b|gpt-?\d|\bllms?\b|"
    r"sprachmodell|language model|chatbot|ki-|\bagenten\b|ai agents?|agentic|"
    r"machine learning|maschinelles lernen|generativ|genai|deepfake)"
)

# Products and vendors the audience works with.
TOOLS = re.compile(
    r"(?i)chatgpt|openai|\bclaude\b|anthropic|\bgemini\b|copilot|microsoft 365|\bm365\b|"
    r"google workspace|\bworkspace\b|notebooklm|\bn8n\b|zapier|make\.com|\bmake (ai|plugin|scenario)|"
    r"deepl|microsoft teams|\bteams\b|outlook|\bexcel\b|powerpoint|sharepoint|google docs|gmail|"
    r"google meet|\bcodex\b|le chat|mistral|perplexity|\bslack\b|\bnotion\b|langdock|aleph alpha|"
    r"\bmeta ai\b|\bdatev\b|\blexware\b"
)

# Relevance for a German small or mid-sized business. Each group counts once
# per story: (points for a hit in the headline, points for a hit in the teaser, label, pattern)
RELEVANCE = [
    (4, 1.5, "rules", re.compile(
        r"(?i)\bai act\b|ki-verordnung|ki-vo\b|\bdsgvo\b|\bgdpr\b|datenschutz|datenschützer|"
        r"data protection|\burteil(t|e|en)?\b|\b(land|oberlandes|bundes|verwaltungs|arbeits|amts)?gericht(shof|s)?\b|"
        r"\bcourt\b|\bruling\b|\bbgh\b|\beugh\b|\bolg\b|aufsichtsbehörde|leitlinie|orientierungshilfe|"
        r"\bguidance\b|\bguidelines\b|\bfrist(en)?\b|\bdeadline|omnibus|urheberrecht|copyright|\bgema\b|"
        r"bundesnetzagentur|\bbfdi\b|\bedpb\b|kennzeichnungspflicht|transparenzpflicht|code of practice|"
        r"verhaltenskodex|\bregulier|\bregulation\b|\bverordnung\b|gesetzentwurf|\bgesetz\b|ki-gesetz|"
        r"bußgeld|\bfine[ds]\b|marktüberwachung|ai office|ki-büro|high-risk|hochrisiko|\bcompliance\b|"
        r"abmahn|\bhaftung|liability|\bverbot|\bban\b")),
    (3, 1, "tool", TOOLS),
    (2, 1, "business", re.compile(
        r"(?i)mittelstand|\bkmu\b|\bsmes?\b|small business|handwerk|unternehmen|\bbetriebe?n?\b|\bfirmen\b|"
        r"\bbusiness(es)?\b|enterprise|arbeitsplatz|workplace|\bat work\b|beschäftigte|mitarbeit|employees|"
        r"\bjobs?\b|produktivität|productivity|\bbüro|förderung|förderprogramm|weiterbildung|schulung|"
        r"ki-kompetenz|ai literacy|arbeitsmarkt|fachkräfte|\badmins?\b|selbstständige|freelancer|"
        r"\bwirtschaft\b|personalwesen|buchhaltung|kundenservice|customer service")),
    (2, 0.5, "study", re.compile(
        r"(?i)\bstudie|umfrage|\bsurvey|\bstudy\b|\breport\b|\bprozent\b|percent|\d ?%|barometer|"
        r"\bindex\b|befragung|erhebung|statistik|jede[rs]? (zweite|dritte|vierte|fünfte|zehnte|zwanzigste)")),
    (2, 0.5, "security", re.compile(
        r"(?i)sicherheitslücke|schwachstelle|vulnerabilit|betrug|\bfraud|phishing|deepfake|datenleck|"
        r"data breach|\bwarnt\b|warnung|\bwarns\b|prompt injection|schadsoftware|malware|cyberangriff|"
        r"\bscam|missbrauch")),
    (1.5, 0, "europe", re.compile(
        r"(?i)\beu\b|\beu-|europa|europe(an)?\b|deutschland|germany|\bgerman\b|\bdeutsche[rsnm]?\b|"
        r"\bdach\b|\bewr\b|\beea\b|bundesregierung|bundestag")),
    (1, 0, "agent or model", re.compile(r"(?i)\bagent|\bmodell|\bmodel\b|\bassistent|assistant")),
]

# A change to a product: counts only next to a tool name or on a vendor's own channel.
CHANGE = (2, "product change", re.compile(
    r"(?i)\bpreis|price|pricing|kostenlos|\bfree\b|\btarif|\babo\b|verfügbar|available|availability|"
    r"rollout|rolling out|roll(s|ed)? out|\blaunch|startet|\bführt\b.{0,40}\bein\b|einführ|funktion|"
    r"feature|\blimits?\b|datenresidenz|data residency|abgeschaltet|deprecat|retire|eingestellt|teurer|"
    r"günstiger|\bnow\b|\bjetzt\b|\bnew\b|\bneue?[rsn]?\b|introduc|\bupdate|integration|plugin|connector"))

# What the digest leaves out. Each group counts once: (penalty, label, pattern)
NOISE = [
    (6, "funding", re.compile(
        r"(?i)finanzierungsrunde|funding round|\braises?\b.{0,30}(\$|million|billion)|series [a-f]\b|"
        r"valuation|\bbewertung\b|bewertet|börsengang|\bipo\b|initial public offering|sammelt .{0,40} ein|"
        r"investor|fundrais|milliarden.{0,40}(fließen|investi|deal)|übernahme|acqui(res|sition)|\bkauft\b")),
    (5, "benchmark or research", re.compile(
        r"(?i)benchmark|leaderboard|\barxiv\b|preprint|\bpaper\b|state[- ]of[- ]the[- ]art|\bsota\b|"
        r"forschende|researchers (find|found|show|say|derail)|\bforscher")),
    (5, "rumour", re.compile(
        r"(?i)\bleak|geleakt|\brumou?r|gerücht|reportedly|angeblich|\binsider|could (launch|be)\b|"
        r"soll .{0,30}(planen|arbeiten)|said to be")),
    (4, "people and drama", re.compile(
        r"(?i)\bceo\b|\bchef\b|\bboss\b|\bfired\b|resigns|rücktritt|\bmusk\b|\baltman\b|verklagt|\bsues?\b|"
        r"\blawsuit\b|\bfeud\b|streit um")),
    (4, "markets and chips", re.compile(
        r"(?i)\baktie|\bshares\b|\bstock\b|earnings|quartalszahlen|\bbörse\b|anleger|wall street|"
        r"wall st\b|nasdaq|market cap|kursrutsch|lockup|nvidia|\bchips?\b|rechenzentr|data cent(er|re)|"
        r"\btoken pro sekunde|tochterfirma")),
    (4, "consumer or entertainment", re.compile(
        r"(?i)\bgaming\b|\bspiele?\b|strategiespiel|video games?|smartphone|\biphone\b|\bpixel \d|"
        r"\btest:|im test\b|\breview\b|\bdeal\b|black friday|podcast|kommentar:|\bopinion\b|\bquiz\b|"
        r"\banzeige\b|sponsored|gewinnspiel|\bfilm\b|\bserie\b|netflix|heise-angebot|\bwebinar\b|"
        r"#heiseshow|\bkolumne\b|hochzeit|wedding|\btrends of\b|xbox|"
        r"smart glasses|\bslop\b")),
    (4, "roundup or how-to", re.compile(
        r"(?i)ki-update|\bkompakt\b|wochenrückblick|weekly (digest|recap)|this week in|"
        r"^how (to\b|\S+ (automated|built|uses|is using))|\bplaybook\b|\bguide\b|\btips\b|"
        r"^\d+ (ways|best|things)|the \d+ best|\bbest .{0,40}\bin 20\d\d|\bvs\.? |compared|case study|"
        r"customer story|\binterview\b|\(g\+\)|prompts that|under the hood|jobs der woche|"
        r"promoted content|partner content|advertorial|deep read|every model|what it's best for|"
        r"^which .{0,60}\?")),
    (3, "developer or admin detail", re.compile(
        r"(?i)\bapi\b|\bsdk\b|\bcli\b|vs code|\bterminal\b|opentelemetry|\bscim\b|status page|statusseite|"
        r"webhook|github|encryption keys|\bcmek\b|terraform|kubernetes|firmware|\bcode node\b")),
    (3, "far from a German office", re.compile(
        r"(?i)china|südkorea|south korea|\bindia|\bindien|us-behörden|pentagon|militär|military|"
        r"\bkrieg\b|\bwar\b|\btrump\b|export (bill|control)|australia")),
]

STOPWORDS = set("""
a an and are as at be by for from has have in into is it its new of on or that the to was will with
how what why you your can could more than their this these after over about says said now just
der die das den dem des ein eine einen einem einer eines und oder aber auch als am an auf aus bei
bis durch für gegen im in ist mit nach nicht noch nun nur ob sich sie sind so über um und unter vom
von vor was wie wird zu zum zur neue neuer neues neuen mehr soll sollen kann können will wollen
laut jetzt künftig erste erster ersten wegen ohne beim dass ihre ihren seine seinen wir uns
ki ai
rolling roll rolls out begins begin today heute get gets getting introducing introduce launch launches
launched starts start startet starten bringt bringen kommt kommen macht machen available update updates
announces announce announced adds add gets says zeigt zeigen gibt geben meet first make makes use using
all every your our their here what when which while still than then also und alle sowie
""".split())

MONTHS = {
    "jan": 1, "januar": 1, "january": 1, "feb": 2, "februar": 2, "february": 2,
    "mar": 3, "mär": 3, "märz": 3, "maerz": 3, "march": 3, "apr": 4, "april": 4,
    "mai": 5, "may": 5, "jun": 6, "juni": 6, "june": 6, "jul": 7, "juli": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "okt": 10, "oct": 10,
    "oktober": 10, "october": 10, "nov": 11, "november": 11, "dez": 12, "dec": 12,
    "dezember": 12, "december": 12,
}
_MONTH_ALT = "|".join(sorted(MONTHS, key=len, reverse=True))
DATE_PATTERNS = [
    ("iso", re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)(?!\d)")),
    ("ymd_dot", re.compile(r"(?<!\d)(20\d\d)\.(\d\d)\.(\d\d)(?!\d)")),
    ("dmy_num", re.compile(r"(?<!\d)(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d\d)(?!\d)")),
    ("dmy_txt", re.compile(r"(?i)(?<!\d)(\d{1,2})(?:st|nd|rd|th|\.)?\s+(%s)\.?,?\s+(20\d\d)(?!\d)" % _MONTH_ALT)),
    ("mdy_txt", re.compile(r"(?i)\b(%s)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)(?!\d)" % _MONTH_ALT)),
    ("url", re.compile(r"/(20\d\d)/(\d{1,2})/(\d{1,2})(?=/|$|-)")),
]


# ------------------------------------------------------------------ time

def _last_sunday(year, month):
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def berlin_offset(utc):
    """UTC offset of German time, without needing a timezone database."""
    start = dt.datetime.combine(_last_sunday(utc.year, 3), dt.time(1), dt.timezone.utc)
    end = dt.datetime.combine(_last_sunday(utc.year, 10), dt.time(1), dt.timezone.utc)
    return dt.timedelta(hours=2 if start <= utc < end else 1)


def to_berlin_date(moment):
    if moment.tzinfo is None:
        return moment.date()
    utc = moment.astimezone(dt.timezone.utc)
    return (utc + berlin_offset(utc)).date()


def today_berlin():
    return to_berlin_date(dt.datetime.now(dt.timezone.utc))


def safe_date(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d))
    except (ValueError, TypeError):
        return None


def find_dates(text, with_url=False):
    """All dates written in a piece of text, as (position, date)."""
    found = []
    for kind, pattern in DATE_PATTERNS:
        if kind == "url" and not with_url:
            continue
        for m in pattern.finditer(text):
            if kind in ("iso", "url", "ymd_dot"):
                d = safe_date(m.group(1), m.group(2), m.group(3))
            elif kind == "dmy_num":
                d = safe_date(m.group(3), m.group(2), m.group(1))
            elif kind == "dmy_txt":
                d = safe_date(m.group(3), MONTHS.get(m.group(2).lower()), m.group(1))
            else:
                d = safe_date(m.group(3), MONTHS.get(m.group(1).lower()), m.group(2))
            if d and 2020 <= d.year <= 2100:
                found.append((m.start(), d))
    found.sort(key=lambda x: x[0])
    return found


def parse_date(value):
    """Parse a feed date (RFC 822, ISO 8601, or anything with a date in it)."""
    if not value:
        return None
    value = value.strip()
    try:
        return to_berlin_date(email.utils.parsedate_to_datetime(value))
    except (TypeError, ValueError, IndexError):
        pass
    iso = value.replace("Z", "+00:00")
    iso = re.sub(r"(\.\d{6})\d+", r"\1", iso)
    try:
        return to_berlin_date(dt.datetime.fromisoformat(iso))
    except ValueError:
        pass
    if re.fullmatch(r"\d{10}(\d{3})?", value):
        stamp = int(value[:10])
        return to_berlin_date(dt.datetime.fromtimestamp(stamp, dt.timezone.utc))
    dates = find_dates(value)
    return dates[0][1] if dates else None


# ------------------------------------------------------------------ text

def strip_tags(text):
    text = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", text or "")
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def norm_url(url):
    url = (url or "").strip()
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query)
             if not k.lower().startswith(("utm_", "wt_", "mc_")) and k.lower() not in ("ref", "source", "fbclid", "gclid")]
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return host + parts.path.rstrip("/") + ("?" + urllib.parse.urlencode(query) if query else "")


def norm_title(title):
    return re.sub(r"[^a-z0-9äöüß]+", " ", (title or "").lower()).strip()


def token_list(text):
    """Significant words of a headline in order, lightly stemmed. A compound
    such as "Gemini-Agenten" yields its parts, so it meets "Gemini agent"."""
    out = []
    for raw in re.findall(r"[a-z0-9äöüß]+(?:[.\-][a-z0-9äöüß]+)*", (text or "").lower()):
        parts = [raw] if re.fullmatch(r"[a-z]+-?\d[\d.]*", raw) or not re.search(r"[.\-]", raw) \
            else re.split(r"[.\-]", raw)
        for tok in parts:
            if tok in STOPWORDS:
                continue
            if len(tok) >= 6 and tok.isalpha():
                tok = re.sub(r"(en|er|es|e|s|n)$", "", tok)
            if len(tok) >= 3 or tok.isdigit():
                out.append(tok)
    return out


def tokens(text):
    return set(token_list(text))


def bigrams(text):
    seq = token_list(text)
    return set(zip(seq, seq[1:]))


# ---------------------------------------------------------------- fetching

def fetch(url, language="de"):
    languages = "en-US,en;q=0.9,de;q=0.6" if language == "en" else "de-DE,de;q=0.9,en;q=0.7"
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
                  "application/json;q=0.9, text/html;q=0.8, */*;q=0.5",
        "Accept-Language": languages,
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as response:
        raw = response.read(MAX_BYTES)
        encoding = (response.headers.get("Content-Encoding") or "").lower()
        charset = response.headers.get_content_charset()
        final_url = response.geturl()
    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError):
            raw = zlib.decompressobj(zlib.MAX_WBITS | 16).decompress(raw)
    elif encoding == "deflate":
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            raw = zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw, charset, final_url


def decode(raw, charset):
    for enc in (charset, "utf-8", "latin-1"):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


# ----------------------------------------------------------------- parsing

def local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def child_text(node, *names):
    for child in node:
        if local(child.tag) in names:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def parse_feed(raw, base_url):
    """RSS 2.0, RSS 1.0 (RDF) and Atom."""
    text = raw.lstrip()
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        # Typical causes: stray control characters or an unescaped ampersand.
        cleaned = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", text)
        cleaned = re.sub(rb"&(?!(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);)", b"&amp;", cleaned)
        root = ET.fromstring(cleaned)
    entries = []
    for node in root.iter():
        name = local(node.tag)
        if name not in ("item", "entry"):
            continue
        title = strip_tags(child_text(node, "title"))
        link = ""
        for child in node:
            if local(child.tag) != "link":
                continue
            href = child.attrib.get("href")
            if href:
                if child.attrib.get("rel", "alternate") == "alternate" or not link:
                    link = href
            elif (child.text or "").strip() and not link:
                link = child.text.strip()
        if not link:
            guid = child_text(node, "guid", "id")
            link = guid if guid.startswith("http") else ""
        date = None
        for key in ("pubdate", "published", "date", "updated", "issued", "created"):
            date = parse_date(child_text(node, key))
            if date:
                break
        if not date:
            compact = re.search(r"/(20\d\d)(\d\d)(\d\d)[_-]", link)
            in_url = find_dates(link, with_url=True)
            date = safe_date(*compact.groups()) if compact else (in_url[-1][1] if in_url else None)
        summary = strip_tags(child_text(node, "description", "summary", "encoded", "content"))[:400]
        labels = [c.attrib.get("term") or (c.text or "") for c in node if local(c.tag) == "category"]
        labels = "; ".join(x.strip() for x in labels if x and x.strip())[:200]
        if labels:
            summary = f"{summary} [{labels}]"
        if title and link:
            entries.append({"title": title, "url": urllib.parse.urljoin(base_url, link),
                            "date": date, "summary": summary})
    return entries


TITLE_KEYS = ("title", "headline", "name", "heading")
DATE_KEYS = ("date", "published", "publishedat", "published_at", "pubdate", "datepublished",
             "publishdate", "publish_date", "created", "createdat", "created_at", "releasedate",
             "release_date", "firstpublished", "displaydate", "updated", "updatedat",
             "updated_at", "modified", "datemodified", "startdate", "start_date")
URL_KEYS = ("url", "link", "href", "permalink", "canonical_url", "canonicalurl", "path", "slug", "uri")
TEXT_KEYS = ("summary", "description", "excerpt", "teaser", "abstract", "subtitle", "body")


def walk_json(node, base_url, out, link_prefix=""):
    if isinstance(node, list):
        for value in node:
            walk_json(value, base_url, out, link_prefix)
        return
    if not isinstance(node, dict):
        return
    lowered = {str(k).lower(): v for k, v in node.items()}

    def pick(keys, want=str):
        for key in keys:
            value = lowered.get(key)
            if isinstance(value, dict):
                value = value.get("rendered") or value.get("text") or value.get("current") or value.get("value")
            if isinstance(value, (int, float)) and want is str and key in DATE_KEYS:
                value = str(int(value))
            if isinstance(value, want) and value:
                return value
        return None

    title, date_raw, link = pick(TITLE_KEYS), pick(DATE_KEYS), pick(URL_KEYS)
    if title and date_raw and link and len(strip_tags(title)) >= 12:
        date = parse_date(str(date_raw))
        if date:
            if not link.startswith(("http", "/")):
                link = link_prefix + link
            out.append({"title": strip_tags(title), "url": urllib.parse.urljoin(base_url, link),
                        "date": date, "summary": strip_tags(pick(TEXT_KEYS) or "")[:400]})
    for value in node.values():
        if isinstance(value, (dict, list)):
            walk_json(value, base_url, out, link_prefix)


def parse_json(text, base_url, link_prefix=""):
    out = []
    walk_json(json.loads(text), base_url, out, link_prefix)
    return out


ANCHOR = re.compile(r"(?is)<a\b([^>]*)>(.*?)</a>")
HREF = re.compile(r"""(?i)\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
HEADING = re.compile(r"(?is)<h([1-5])\b[^>]*>(.*?)</h\1>")
GENERIC_LINK = re.compile(r"(?i)^(read more|learn more|more|mehr( erfahren| lesen)?|weiterlesen|weiter lesen|"
                          r"zur pressemitteilung|details|\w+_read_more|download.*)$")
TITLE_CLASS = re.compile(r"""(?is)<(\w+)\b[^>]*class\s*=\s*["'][^"']*(?:title|headline)[^"']*["'][^>]*>(.*?)</\1>""")


def clean_html(text):
    text = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", text)
    return re.sub(r"(?s)<!--.*?-->", " ", text)


def parse_html_links(text, base_url, link_pattern=None):
    """Listing pages: every headline link with a date in or near it."""
    body = clean_html(text)
    marks = find_dates(body)
    positions = [p for p, _ in marks]
    pattern = re.compile(link_pattern) if link_pattern else None
    heads = [(h.end(), strip_tags(h.group(2))) for h in HEADING.finditer(body)]
    head_ends = [e for e, _ in heads]
    best = {}
    for m in ANCHOR.finditer(body):
        href = HREF.search(m.group(1))
        if not href:
            continue
        target = html.unescape(next(g for g in href.groups() if g is not None)).strip()
        if not target or target.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urllib.parse.urljoin(base_url, target)
        if pattern and not pattern.search(url):
            continue
        inner = m.group(2)
        heading = HEADING.search(inner) or TITLE_CLASS.search(inner)
        title = strip_tags(heading.group(2) if heading else inner)
        date = None
        inner_dates = find_dates(strip_tags(inner))
        if inner_dates:
            date = inner_dates[0][1]
            if not heading:
                for _, pat in DATE_PATTERNS[:5]:
                    title = pat.sub(" ", title)
                title = re.sub(r"\s+", " ", title).strip(" -|·,:")
        if not date:
            url_dates = find_dates(url, with_url=True)
            if url_dates:
                date = url_dates[-1][1]
        if not date and marks:
            # Nearest date after the link (up to 700 characters), else just before it.
            i = bisect.bisect_left(positions, m.end())
            if i < len(marks) and marks[i][0] - m.end() <= 700:
                date = marks[i][1]
            else:
                j = bisect.bisect_left(positions, m.start()) - 1
                if j >= 0 and m.start() - marks[j][0] <= 400:
                    date = marks[j][1]
        if len(title) < 20 or GENERIC_LINK.search(title):
            # "Read more" style link: the headline is the heading just above it.
            k = bisect.bisect_right(head_ends, m.start()) - 1
            if k >= 0 and m.start() - heads[k][0] <= 1500 and len(heads[k][1]) >= 20:
                title = heads[k][1]
                if marks:
                    j = bisect.bisect_left(positions, heads[k][0]) - 1
                    if j >= 0 and heads[k][0] - marks[j][0] <= 600:
                        date = marks[j][1]
        if not date or not 20 <= len(title) <= 240 or GENERIC_LINK.search(title):
            continue
        key = norm_url(url)
        if key not in best or len(title) > len(best[key]["title"]):
            best[key] = {"title": title, "url": url, "date": date, "summary": ""}
    return list(best.values())


def parse_html_changelog(text, base_url):
    """Release notes: a heading with a date, then the entries of that date."""
    body = clean_html(text)
    heads = [(m.start(), m.end(), int(m.group(1)), strip_tags(m.group(2)),
              re.search(r"""(?i)\bid\s*=\s*["']([^"']+)""", m.group(0)))
             for m in HEADING.finditer(body)]
    entries = []
    for i, (start, end, level, label, ident) in enumerate(heads):
        dates = find_dates(label)
        if not dates:
            continue
        date = dates[0][1]
        anchor = ident.group(1) if ident else date.isoformat()
        rest = label
        for _, pat in DATE_PATTERNS[:5]:
            rest = pat.sub(" ", rest)
        rest = re.sub(r"\s+", " ", rest).strip(" -|·,:()")
        subs, stop = [], len(body)
        for s2, e2, lvl2, label2, ident2 in heads[i + 1:]:
            if find_dates(label2) or lvl2 < level:
                stop = s2
                break
            if len(label2) >= 3:
                subs.append((label2, ident2.group(1) if ident2 else anchor, s2, e2))
        if len(rest) >= 12:
            lead = strip_tags(body[end:min(stop, end + 1500)])[:400]
            entries.append({"title": rest, "url": f"{base_url}#{anchor}", "date": date,
                            "summary": lead, "page_url": True})
        for n, (label2, anchor2, s2, e2) in enumerate(subs):
            nxt = subs[n + 1][2] if n + 1 < len(subs) else stop
            lead = strip_tags(body[e2:min(nxt, e2 + 1500)])[:400]
            if len(label2) < 25:      # a bare section name such as "Teams": add what it says
                first = re.split(r"(?<=[.!?])\s", lead)[0][:130]
                if len(first) < 15:
                    continue
                entries.append({"title": f"{label2}: {first}", "match": label2, "url": f"{base_url}#{anchor2}",
                                "date": date, "summary": lead, "page_url": True})
                continue
            entries.append({"title": label2, "url": f"{base_url}#{anchor2}", "date": date,
                            "summary": lead, "page_url": True})
        if len(rest) < 12 and not subs:
            lead = strip_tags(body[end:min(stop, end + 1500)])
            if len(lead) >= 20:
                title = re.split(r"(?<=[.!?])\s", lead)[0][:140]
                entries.append({"title": title, "url": f"{base_url}#{anchor}", "date": date,
                                "summary": lead[:400], "page_url": True})
    return entries


def embedded_json(text, base_url):
    """Entries from JSON embedded in a page (JSON-LD, Next.js data)."""
    out = []
    for m in re.finditer(r'(?is)<script[^>]*type\s*=\s*["\']application/(?:ld\+)?json["\'][^>]*>(.*?)</script>', text):
        try:
            walk_json(json.loads(html.unescape(m.group(1)).strip()), base_url, out)
        except (ValueError, RecursionError):
            continue
    return out


def parse_source(source, raw, charset, final_url):
    fmt = (source.get("format") or "auto").lower()
    base = final_url or source["url"]
    head = raw[:600].lstrip().lower()
    if fmt in ("rss", "atom", "feed") or (fmt == "auto" and (
            head.startswith(b"<?xml") or b"<rss" in head or b"<feed" in head or b"<rdf" in head)):
        if b"<html" in head and b"<rss" not in head and b"<feed" not in head:
            raise ValueError("expected a feed, got an HTML page")
        return parse_feed(raw, base), "feed"
    text = decode(raw, charset)
    if fmt == "json" or (fmt == "auto" and head[:1] in (b"{", b"[")):
        return parse_json(text, base, source.get("link_prefix", "")), "json"
    if fmt == "html_changelog":
        return parse_html_changelog(text, source["url"]), "html_changelog"
    if fmt == "markdown":
        # Dated lists in markdown: turn [title](url) into links and reuse the link parser.
        text = re.sub(r"\[([^\]\n]{12,})\]\((https?://[^)\s]+)\)",
                      lambda m: f'<a href="{m.group(2)}">{html.escape(m.group(1))}</a>', html.escape(text, quote=False))
        return parse_html_links(text, base, source.get("link_pattern")), "markdown"
    entries = parse_html_links(text, base, source.get("link_pattern"))
    if fmt == "auto" and not entries:
        entries = embedded_json(text, base)
        if not entries:
            return parse_html_changelog(text, source["url"]), "html_changelog"
        return entries, "html_json"
    return entries, "html_links"


def collect_source(source):
    started = time.monotonic()
    result = {"source": source, "entries": [], "error": None, "format": None}
    try:
        raw, charset, final_url = fetch(source["url"], source.get("language", "de"))
        entries, fmt = parse_source(source, raw, charset, final_url)
        result["format"] = fmt
        dated = [e for e in entries if e.get("date")]
        if source.get("title_strip"):
            rule = re.compile(source["title_strip"])
            for e in dated:
                e["title"] = rule.sub("", e["title"]).strip()
        for key, keep in (("include", True), ("exclude", False)):
            if source.get(key):
                rule = re.compile(source[key])
                dated = [e for e in dated if bool(rule.search(e["title"] + " " + e.get("summary", ""))) == keep]
        if not dated:
            result["error"] = "no dated entries found" if not entries else "entries carry no dates"
        result["entries"] = dated
    except urllib.error.HTTPError as err:
        result["error"] = f"HTTP {err.code}"
    except urllib.error.URLError as err:
        result["error"] = f"network: {err.reason}"
    except (TimeoutError, OSError) as err:
        result["error"] = f"network: {err or type(err).__name__}"
    except ET.ParseError as err:
        result["error"] = f"broken XML: {err}"
    except Exception as err:  # one bad source must never stop the run
        result["error"] = f"{type(err).__name__}: {err}"
    result["seconds"] = round(time.monotonic() - started, 1)
    return result


def collect_all(sources):
    """Fetch every source at once. Daemon threads, so a server that never
    finishes answering cannot keep the script alive past the time budget."""
    results = [None] * len(sources)

    def work(i):
        results[i] = collect_source(sources[i])

    threads = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(len(sources))]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + TOTAL_BUDGET
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return [r or {"source": sources[i], "entries": [], "format": None,
                  "error": f"no answer within {TOTAL_BUDGET} s", "seconds": TOTAL_BUDGET}
            for i, r in enumerate(list(results))]


# ----------------------------------------------------------------- covered

def load_covered(anchor):
    """Titles, URLs and topics of the last day files before the anchor day."""
    files = []
    for path in DAYS.glob("*.json"):
        try:
            day = dt.date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day < anchor:
            files.append((day, path))
    files.sort(reverse=True)
    urls, titles, topics = set(), set(), []
    for day, path in files[:COVERED_FILES]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for item in data.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = item.get("title", "")
            titles.add(norm_title(title))
            for src in (item.get("sources") or []) + ([item["source"]] if isinstance(item.get("source"), dict) else []):
                if isinstance(src, dict) and src.get("url"):
                    urls.add(norm_url(src["url"]))
            if (anchor - day).days <= COVERED_DAYS:
                words = tokens(title + " " + " ".join(t for t in item.get("tags") or [] if isinstance(t, str)))
                topics.append((day.isoformat(), title, (words, bigrams(title))))
    return urls, titles, topics


# ----------------------------------------------------------------- scoring

RECENCY = {0: 3, 1: 3, 2: 2, 3: 1}      # days before the anchor day: points
# An authority or a study body writing about AI is nearly always a story for this audience.
KIND_BONUS = {"regulator": (2, "authority"), "study": (2, "study body")}


def score_entry(entry, source, anchor):
    """Source weight + recency + relevance - noise, with the reasons spelled out."""
    title, teaser = entry["title"], entry.get("summary", "")
    age = (anchor - entry["date"]).days
    weight = float(source.get("weight", 3))
    recency = RECENCY.get(age, 0)
    score = weight + recency
    label = "today" if age == 0 else "yesterday" if age == 1 else f"{age} days old"
    why = [f"source weight {weight:g}", f"{label} +{recency}"]
    if source.get("kind") in KIND_BONUS:
        points, name = KIND_BONUS[source["kind"]]
        score += points
        why.append(f"{name} +{points}")
    tool_hit = False
    for in_title, in_teaser, name, pattern in RELEVANCE:
        hit = pattern.search(title)
        if hit:
            score += in_title
            why.append(f"{name} '{hit.group(0).strip().lower()}' +{in_title:g}")
        elif in_teaser and pattern.search(teaser):
            score += in_teaser
            why.append(f"{name} in teaser +{in_teaser:g}")
        else:
            continue
        tool_hit = tool_hit or name == "tool"
    points, name, pattern = CHANGE
    hit = pattern.search(title)
    if hit and (tool_hit or source.get("kind") == "primary_vendor"):
        score += points
        why.append(f"{name} '{hit.group(0).strip().lower()}' +{points}")
    for points, name, pattern in NOISE:
        hit = pattern.search(title) or pattern.search(teaser[:200])
        if hit:
            score -= points
            why.append(f"{name} '{hit.group(0).strip().lower()}' -{points}")
    return score, why


def same_story(a, b, idf, idf_max, loose=False):
    """Do two headlines tell the same story? a and b are (words, word pairs).
    Strict for merging outlets; loose for the "possibly covered" warning,
    where a false alarm only costs the editor one look."""
    shared = a[0] & b[0]
    if len(shared) < 2:
        return False
    weigh = lambda toks: sum(idf.get(t, idf_max) for t in toks)
    ratio = weigh(shared) / max(1e-9, min(weigh(a[0]), weigh(b[0])))
    if ratio >= 0.8 and weigh(shared) >= idf_max:
        return True
    if len(shared) >= 3 and ratio >= 0.5 and weigh(shared) >= 1.5 * idf_max:
        return True
    # A shared word pair such as "Claude Duet" or "Nano Banana": a product name.
    named = any(weigh(pair) >= (0.8 if loose else 1.15) * idf_max for pair in a[1] & b[1])
    return named and (loose or len(shared) >= 3)


def group_stories(cands):
    """Merge the same story from several outlets into one candidate."""
    df = {}
    for c in cands:
        for tok in c["tokens"]:
            df[tok] = df.get(tok, 0) + 1
    n = max(1, len(cands))
    idf = {tok: math.log(1 + n / count) for tok, count in df.items()}
    idf_max = math.log(1 + n)
    groups = []
    for cand in sorted(cands, key=lambda c: -c["score"]):
        home = None
        for group in groups:
            lead = group[0]
            if cand["source"] == lead["source"] or abs((cand["date"] - lead["date"]).days) > 3:
                continue
            if same_story((cand["tokens"], cand["pairs"]), (lead["tokens"], lead["pairs"]), idf, idf_max):
                home = group
                break
        if home is None:
            groups.append([cand])
        else:
            home.append(cand)
    return groups, idf, idf_max


KIND_RANK = {"primary_vendor": 0, "regulator": 0, "study": 1, "german_press": 2, "international_press": 3}


def build_candidates(results, anchor, days):
    first_day = anchor - dt.timedelta(days=days)
    covered_urls, covered_titles, covered_topics = load_covered(anchor)
    stats = {"in_window": 0, "not_ai": 0, "covered": 0}
    cands, seen = [], set()
    for result in results:
        source = result["source"]
        for entry in result["entries"]:
            if not first_day <= entry["date"] <= anchor:
                continue
            stats["in_window"] += 1
            text = entry["title"] + " " + entry.get("summary", "")
            if source.get("require_ai") and not (AI_GATE.search(text) or TOOLS.search(entry["title"])):
                stats["not_ai"] += 1
                continue
            url_key = entry["url"] if entry.get("page_url") else norm_url(entry["url"])
            title_key = norm_title(entry["title"])
            if (url_key, title_key) in seen or (source["name"], title_key) in seen:
                continue
            seen.add((url_key, title_key))
            seen.add((source["name"], title_key))
            if title_key in covered_titles or (not entry.get("page_url") and url_key in covered_urls):
                stats["covered"] += 1
                continue
            score, why = score_entry(entry, source, anchor)
            cands.append({
                "title": entry["title"], "url": entry["url"], "date": entry["date"],
                "source": source["name"], "kind": source.get("kind", ""),
                "language": source.get("language", ""), "summary": entry.get("summary", ""),
                "score": score, "why": why,
                "tokens": tokens(entry.get("match") or entry["title"]),
                "pairs": bigrams(entry.get("match") or entry["title"]),
            })
    groups, idf, idf_max = group_stories(cands)
    stories = []
    for group in groups:
        group.sort(key=lambda c: (KIND_RANK.get(c["kind"], 9), -c["score"]))
        lead = dict(group[0])
        lead["score"] = max(c["score"] for c in group)
        others = []
        for c in group[1:]:
            if c["source"] != lead["source"] and c["source"] not in [o["source"] for o in others]:
                others.append({"source": c["source"], "url": c["url"], "title": c["title"]})
        if others:
            bonus = min(3, len(others))
            lead["score"] += bonus
            lead["why"] = lead["why"] + [f"{len(others) + 1} outlets +{bonus}"]
        lead["also"] = others
        # A story the digest already ran must not come back: flag look-alikes.
        lead["covered_hint"] = None
        for day, title, topic in covered_topics:
            if any(same_story((c["tokens"], c["pairs"]), topic, idf, idf_max, loose=True) for c in group):
                lead["covered_hint"] = f"{day}: {title}"
                lead["score"] -= 2
                lead["why"] = lead["why"] + ["looks like a story already covered -2"]
                break
        stories.append(lead)
    stories.sort(key=lambda s: (-s["score"], -s["date"].toordinal(), s["title"]))
    return stories, stats


# ------------------------------------------------------------------ output

def print_health(results, anchor):
    print(f"{'source':38} {'status':28} {'format':15} {'dated':>5} {'newest':10} {'secs':>4}")
    for r in results:
        entries = r["entries"]
        newest = max((e["date"] for e in entries), default=None)
        status = "ok" if not r["error"] else r["error"][:28]
        print(f"{r['source']['name'][:38]:38} {status:28} {(r['format'] or '-'):15} "
              f"{len(entries):>5} {(newest.isoformat() if newest else '-'):10} {r['seconds']:>4}")


def main():
    parser = argparse.ArgumentParser(description="Collect candidate stories for the daily digest.")
    parser.add_argument("--days", type=int, default=3, help="how many days back to look (default 3)")
    parser.add_argument("--date", help="anchor day YYYY-MM-DD (default: today, German time)")
    parser.add_argument("--top", type=int, default=40, help="how many candidates to print (default 40)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument("--health", action="store_true", help="print one status line per source")
    parser.add_argument("--only", help="use only sources whose name contains this text; with --health it also lists their newest entries")
    parser.add_argument("--sources", default=str(SOURCES), help="path to the source list")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    try:
        anchor = dt.date.fromisoformat(args.date) if args.date else today_berlin()
    except ValueError:
        print(f"--date must be YYYY-MM-DD, got {args.date!r}", file=sys.stderr)
        return 2
    try:
        config = json.loads(Path(args.sources).read_text(encoding="utf-8"))
        sources = [dict(s, url=s["url"].replace("{year}", str(anchor.year)))
                   for s in config["sources"] if s.get("url") and not s.get("disabled")]
    except (OSError, ValueError, KeyError) as err:
        print(f"cannot read the source list {args.sources}: {err}", file=sys.stderr)
        return 2

    if args.only:
        sources = [s for s in sources if args.only.lower() in s["name"].lower()]
    if not sources:
        print("no sources to fetch", file=sys.stderr)
        return 2

    started = time.monotonic()
    results = collect_all(sources)
    elapsed = time.monotonic() - started
    failed = [r for r in results if r["error"]]

    if args.health:
        print_health(results, anchor)
        if args.only:
            for r in results:
                print(f"\n{r['source']['name']}: newest entries")
                for e in sorted(r["entries"], key=lambda e: e["date"], reverse=True)[:12]:
                    print(f"  {e['date']}  {e['title'][:110]}\n              {e['url'][:140]}")
        print(f"\n{len(results) - len(failed)} of {len(results)} sources ok, {elapsed:.1f} s")
        return 0

    stories, stats = build_candidates(results, anchor, max(0, args.days))
    first_day = anchor - dt.timedelta(days=max(0, args.days))

    if args.json:
        payload = {
            "anchor": anchor.isoformat(), "days": args.days, "window_start": first_day.isoformat(),
            "seconds": round(elapsed, 1), "sources_ok": len(results) - len(failed),
            "sources_failed": [{"name": r["source"]["name"], "url": r["source"]["url"], "error": r["error"]} for r in failed],
            "stats": stats,
            "candidates": [{
                "rank": i, "score": round(s["score"], 1), "title": s["title"], "date": s["date"].isoformat(),
                "source": s["source"], "kind": s["kind"], "language": s["language"], "url": s["url"],
                "why": s["why"], "also": s["also"], "covered_hint": s["covered_hint"], "teaser": s["summary"][:240],
            } for i, s in enumerate(stories[:args.top], 1)],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"Candidates for {anchor.isoformat()}: published {first_day.isoformat()} to {anchor.isoformat()}")
    print(f"{len(results) - len(failed)} of {len(results)} sources answered in {elapsed:.1f} s. "
          f"{stats['in_window']} entries in the window, {stats['not_ai']} not about AI, "
          f"{stats['covered']} already covered, {len(stories)} stories left. Showing the top {min(args.top, len(stories))}.")
    print()
    for i, s in enumerate(stories[:args.top], 1):
        print(f"{i:>2}. [{s['score']:.1f}] {s['date'].isoformat()}  {s['source']}")
        print(f"    {s['title'][:200]}")
        print(f"    {s['url']}")
        for other in s["also"][:3]:
            print(f"    also {other['source']}: {other['title'][:90]}  {other['url'][:160]}")
        print(f"    why: {'; '.join(s['why'])}")
        if s["covered_hint"]:
            print(f"    CHECK, possibly covered on {s['covered_hint']}")
    if not stories:
        print("No candidates. If most sources failed, the network is the problem.")
    print()
    if failed:
        print(f"Sources that failed ({len(failed)}):")
        for r in failed:
            print(f"  - {r['source']['name']}: {r['error']}  {r['source']['url']}")
    else:
        print("All sources answered.")
    quiet = [r["source"]["name"] for r in results if not r["error"]
             and not any(first_day <= e["date"] <= anchor for e in r["entries"])]
    if quiet:
        print(f"Answered but nothing new in the window ({len(quiet)}): {', '.join(quiet)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
