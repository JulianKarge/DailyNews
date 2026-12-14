#!/usr/bin/env python3
"""Build the DailyNews feed from the day files.

The news agent writes exactly one file, data/api/days/YYYY-MM-DD.json, with
the editorial fields only. This script checks the day against the editorial
rules, renders its covers, fills in every derived field and regenerates
everything else:

    data/api/days/DATE.json   normalized in place
    covers/DATE.svg, DATE-N.svg   cover of the day and one picture per item
    data/api/index.json       entry for DATE added or replaced
    data/api/latest.json      copy of the newest day in the feed
    data/news.json            legacy index, entry for DATE added or replaced
    pages/DATE.html           static day page
    news/DATE.md              markdown archive

Usage:
    python3 scripts/build_feed.py --date 2026-12-14            build one day
    python3 scripts/build_feed.py --date 2026-12-14 --check    validate only
    python3 scripts/build_feed.py --rebuild                    every day again
    python3 scripts/build_feed.py --rebuild --check            validate every day

--rebuild recomputes the derived fields, the covers and the index for every
day file without changing editorial text. Days in the old format (written
before 2026-12-14, no ball_take) keep their text and their existing keys;
they only receive issue, the image fields, an inferred mood and an inferred
category per item.

Standard library only. Exits with status 1 and a list of problems when a day
file breaks a rule; nothing is written in that case.
"""

import argparse
import copy
import datetime as dt
import hashlib
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DAYS = ROOT / "data" / "api" / "days"
COVERS = ROOT / "covers"
BASE_URL = "https://juliankarge.github.io/DailyNews/"
COVER_BASE = BASE_URL + "covers/"
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
DEFAULT_ACCENT = "#3369f2"

MIN_ITEMS, MAX_ITEMS = 2, 4
DUPLICATE_LOOKBACK_DAYS = 21
MAX_SOURCE_AGE_DAYS = 5

# The last day written in the old format. Only built days up to this date
# that carry no ball_take are treated as "old format". Every later day must
# be in the current format, whatever it looks like.
LAST_OLD_FORMAT_DAY = "2026-12-13"

MOODS = ["happy", "curious", "amazed", "skeptical", "alert", "calm"]
MOOD_ALT = {
    "happy": "gut gelaunt",
    "curious": "neugierig",
    "amazed": "staunend",
    "skeptical": "skeptisch",
    "alert": "wachsam",
    "calm": "entspannt",
}
CATEGORIES = {
    "tools": "Werkzeuge",
    "rules": "Regeln und Recht",
    "study": "Studien und Zahlen",
    "models": "Modelle und Agenten",
    "security": "Sicherheit",
    "practice": "Praxis",
}

SUMMARY_KEYS = [
    "id", "date", "weekday", "date_label", "title", "dek", "language", "status",
    "tags", "hero", "canonical_url", "web_url",
]
HYPE_WORDS = [
    "revolutionär", "disruptiv", "game-changer", "gamechanger", "next-level",
    "bahnbrechend", "ai-powered", "synergetisch", "ganzheitlich",
]
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")


# ---------------------------------------------------------------- files

def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def to_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def write_text(path, text):
    """Write UTF-8 with LF line ends, only if the content really changes.

    A checkout with CRLF line ends (Windows, core.autocrlf) counts as
    unchanged, so a rebuild that changes nothing touches nothing.
    """
    data = text.encode("utf-8")
    if path.exists():
        old = path.read_bytes()
        if old == data or old.replace(b"\r\n", b"\n") == data:
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def rel(path):
    return path.relative_to(ROOT).as_posix()


def clean(text):
    """Trim, collapse whitespace, and replace long dashes (house style)."""
    if not isinstance(text, str):
        return text
    text = re.sub(r"\s+[—–]\s+", ", ", text)
    text = text.replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", text).strip()


def uniq_sources(sources):
    seen, out = set(), []
    for s in sources:
        if isinstance(s, dict) and s.get("url") and s["url"] not in seen:
            seen.add(s["url"])
            out.append({"name": clean(s.get("name", "")), "url": s["url"].strip()})
    return out


def date_label(date):
    d = dt.date.fromisoformat(date)
    return f"{WEEKDAYS[d.weekday()]}, {d.strftime('%d.%m.%Y')}"


def is_built(day):
    return "id" in day and "canonical_url" in day


def is_old_format(day, date):
    """A day published before the current format existed: text is left alone."""
    return date <= LAST_OLD_FORMAT_DAY and is_built(day) and "ball_take" not in day


# ---------------------------------------------------------------- current format

def normalize(day, date):
    """Fill every derived field so the agent only writes editorial content.

    issue and the image fields are placeholders here; set_derived() fills them
    once the covers exist.
    """
    weekday = WEEKDAYS[dt.date.fromisoformat(date).weekday()]
    label = date_label(date)

    items = []
    for raw in day.get("items") or []:
        if not isinstance(raw, dict):
            items.append(raw)
            continue
        sources = uniq_sources((raw.get("sources") or []) + ([raw["source"]] if raw.get("source") else []))
        primary = raw.get("source") if isinstance(raw.get("source"), dict) else None
        if primary and primary.get("url"):
            primary = {"name": clean(primary.get("name", "")), "url": primary["url"].strip()}
            sources = [primary] + [s for s in sources if s["url"] != primary["url"]]
        elif sources:
            primary = sources[0]
        category = raw.get("category")
        if isinstance(category, str):
            category = category.strip().lower()
        published = raw.get("published")
        if isinstance(published, str):
            published = published.strip()
        items.append({
            "title": clean(raw.get("title", "")),
            "summary": clean(raw.get("summary", "")),
            "why_it_matters": clean(raw.get("why_it_matters", "")),
            "category": category,
            "category_label": CATEGORIES.get(category, "") if isinstance(category, str) else "",
            "published": published,
            "image": "",
            "source": primary or {"name": "", "url": ""},
            "sources": sources,
            "tags": [clean(t) for t in (raw.get("tags") or []) if isinstance(t, str) and t.strip()],
            "confidence": raw.get("confidence", "medium"),
        })

    all_sources = uniq_sources([s for it in items if isinstance(it, dict) for s in it["sources"]])
    tags = []
    for it in items:
        if isinstance(it, dict):
            for t in it["tags"]:
                if t not in tags:
                    tags.append(t)

    mood = day.get("mood")
    if isinstance(mood, str):
        mood = mood.strip().lower()

    hero = day.get("hero") if isinstance(day.get("hero"), dict) else {}
    out = {
        "schema_version": "1.0",
        "id": date,
        "date": date,
        "weekday": weekday,
        "date_label": label,
        "title": f"Daily AI News, {label}",
        "issue": 0,
        "dek": clean(day.get("dek", "")),
        "summary": clean(day.get("summary", "")) or clean(day.get("dek", "")),
        "mood": mood,
        "ball_take": clean(day.get("ball_take", "")),
    }
    fact = day.get("fact")
    if isinstance(fact, dict):
        out["fact"] = {"value": clean(fact.get("value", "")), "label": clean(fact.get("label", ""))}
    elif fact is not None:
        out["fact"] = fact  # wrong type, reported by validate()
    backfilled = day.get("backfilled")
    if backfilled is True:
        out["backfilled"] = True
    elif backfilled not in (None, False):
        out["backfilled"] = backfilled  # wrong type, reported by validate()
    out.update({
        "language": "de",
        "status": "published",
        "generated_at": day.get("generated_at") or "",
        "tags": tags,
        "hero": {
            "topic": clean(hero.get("topic", "")) or clean(day.get("dek", "")),
            "accent": hero.get("accent") or DEFAULT_ACCENT,
            "image": "",
            "image_alt": "",
        },
        "canonical_url": f"{BASE_URL}data/api/days/{date}.json",
        "web_url": f"{BASE_URL}pages/{date}.html",
        "items": items,
        "sources": all_sources,
    })
    return out


def check_prose(problems, where, text, lo, hi):
    if not isinstance(text, str) or not text:
        problems.append(f"{where}: missing")
        return
    if not lo <= len(text) <= hi:
        problems.append(f"{where}: {len(text)} characters, must be {lo} to {hi}")
    if "**" in text or re.search(r"(^|\s)#{1,6}\s", text) or "](" in text:
        problems.append(f"{where}: contains markdown, write plain text")
    if re.search(r"https?://", text):
        problems.append(f"{where}: contains a URL, put links in sources only")
    if re.search(r"\bQuelle\s*:", text):
        problems.append(f"{where}: contains a 'Quelle:' marker, put links in sources only")
    if "!" in text:
        problems.append(f"{where}: contains an exclamation mark, end the sentence with a full stop")
    if EMOJI.search(text):
        problems.append(f"{where}: contains an emoji or symbol character, write plain text")
    lowered = text.lower()
    for word in HYPE_WORDS:
        if word in lowered:
            problems.append(f"{where}: uses the banned hype word '{word}'")


def check_published(problems, where, published, date):
    if not published:
        problems.append(f"{where}: missing, give the date the main source was published as YYYY-MM-DD")
        return
    try:
        if not isinstance(published, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", published):
            raise ValueError
        pub = dt.date.fromisoformat(published)
    except ValueError:
        problems.append(f"{where}: {published!r} is not a date in the form YYYY-MM-DD")
        return
    day = dt.date.fromisoformat(date)
    if pub > day:
        problems.append(
            f"{where}: {published} is after the day {date}; a story cannot be newer than its issue, "
            "check the date or move the story to a later day"
        )
    elif (day - pub).days > MAX_SOURCE_AGE_DAYS:
        problems.append(
            f"{where}: {published} is {(day - pub).days} days before {date}, the limit is "
            f"{MAX_SOURCE_AGE_DAYS} days; pick a fresher story"
        )


def validate(day, date, other_days):
    """Editorial rules for a day in the current format.

    other_days maps date -> day (raw or built) for the duplicate check.
    """
    problems = []
    check_prose(problems, "dek", day["dek"], 60, 320)
    check_prose(problems, "summary", day["summary"], 60, 500)

    mood = day["mood"]
    if mood is None or mood == "":
        problems.append(f"mood: missing, set one of {', '.join(MOODS)}")
    elif mood not in MOODS:
        problems.append(f"mood: {mood!r} is not allowed, use one of {', '.join(MOODS)}")
    check_prose(problems, "ball_take", day["ball_take"], 40, 160)

    if "fact" in day:
        fact = day["fact"]
        if not isinstance(fact, dict):
            problems.append("fact: must be an object with value and label, or leave the field out")
        else:
            value = fact["value"]
            if not isinstance(value, str) or not value:
                problems.append("fact.value: missing, give the number as text (for example '38 %') or leave fact out")
            elif len(value) > 12:
                problems.append(f"fact.value: {len(value)} characters, at most 12 (the number only, the rest goes in label)")
            check_prose(problems, "fact.label", fact["label"], 30, 140)
    if "backfilled" in day and day["backfilled"] is not True:
        problems.append("backfilled: must be true (a day written after the fact) or left out")

    items = day["items"]
    if not MIN_ITEMS <= len(items) <= MAX_ITEMS:
        problems.append(f"items: {len(items)} items, must be {MIN_ITEMS} to {MAX_ITEMS} (aim for 3)")

    seen_urls = set()
    for i, it in enumerate(items, 1):
        w = f"items[{i}]"
        if not isinstance(it, dict):
            problems.append(f"{w}: must be an object")
            continue
        check_prose(problems, f"{w}.title", it["title"], 20, 100)
        check_prose(problems, f"{w}.summary", it["summary"], 150, 600)
        check_prose(problems, f"{w}.why_it_matters", it["why_it_matters"], 150, 600)
        category = it["category"]
        if category is None or category == "":
            problems.append(f"{w}.category: missing, set one of {', '.join(CATEGORIES)}")
        elif category not in CATEGORIES:
            problems.append(f"{w}.category: {category!r} is not allowed, use one of {', '.join(CATEGORIES)}")
        check_published(problems, f"{w}.published", it["published"], date)
        if it["confidence"] not in ("high", "medium"):
            problems.append(f"{w}.confidence: must be 'high' or 'medium'; drop items you cannot confirm")
        if not 2 <= len(it["tags"]) <= 6:
            problems.append(f"{w}.tags: {len(it['tags'])} tags, must be 2 to 6")
        if not it["sources"]:
            problems.append(f"{w}.sources: at least one source is required")
        for s in it["sources"]:
            if not s["name"]:
                problems.append(f"{w}.sources: source without a name ({s['url']})")
            if not re.match(r"^https://[^\s/]+\.[^\s/]+(/\S*)?$", s["url"]):
                problems.append(f"{w}.sources: not a full https URL: {s['url']!r}")
        url = it["source"]["url"]
        if url in seen_urls:
            problems.append(f"{w}.source: same main source as another item today ({url})")
        seen_urls.add(url)

    # No repeats: a main source used in the recent past is old news.
    target = dt.date.fromisoformat(date)
    for other_name in sorted(other_days):
        other_date = dt.date.fromisoformat(other_name)
        if other_date >= target or (target - other_date).days > DUPLICATE_LOOKBACK_DAYS:
            continue
        other_items = [it for it in other_days[other_name].get("items") or [] if isinstance(it, dict)]
        old_urls = {
            s.get("url") for it in other_items for s in it.get("sources") or [] if isinstance(s, dict)
        }
        old_titles = {str(it.get("title", "")).strip().lower() for it in other_items}
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                continue
            if it["source"]["url"] and it["source"]["url"] in old_urls:
                problems.append(f"items[{i}]: main source was already used on {other_name}, pick a new story")
            if it["title"] and it["title"].strip().lower() in old_titles:
                problems.append(f"items[{i}]: same title as an item on {other_name}")
    return problems


# ---------------------------------------------------------------- old format

def check_old_format(day, date):
    """Old days are not edited, so only check that they can be built at all."""
    problems = []
    if day.get("date") != date:
        problems.append(f"date: is {day.get('date')!r}, must match the file name {date}")
    items = day.get("items")
    if not isinstance(items, list) or not items:
        problems.append("items: must be a list with at least one item")
    else:
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict) or not isinstance(it.get("title"), str) or not it["title"].strip():
                problems.append(f"items[{i}]: must be an object with a title")
    if "hero" in day and not isinstance(day["hero"], dict):
        problems.append("hero: must be an object")
    return problems


def editorial_only(day):
    """Copy of an old day without the keys this script adds, for inference."""
    probe = copy.deepcopy(day)
    for key in ("issue", "mood"):
        probe.pop(key, None)
    if isinstance(probe.get("hero"), dict):
        probe["hero"].pop("image", None)
        probe["hero"].pop("image_alt", None)
    for it in probe.get("items") or []:
        for key in ("category", "category_label", "image"):
            it.pop(key, None)
    return probe


def infer_old_format(cover_art, day, date):
    """Set mood and item categories on an old day from the cover art module."""
    probe = editorial_only(day)
    mood = cover_art.infer_mood(probe)
    if mood not in MOODS:
        sys.exit(f"cover_art.infer_mood returned {mood!r} for {date}; it must return one of {', '.join(MOODS)}.")
    day["mood"] = mood
    for i, (it, probe_item) in enumerate(zip(day["items"], probe["items"]), 1):
        category = cover_art.infer_category(probe_item)
        if category not in CATEGORIES:
            sys.exit(
                f"cover_art.infer_category returned {category!r} for {date} items[{i}]; "
                f"it must return one of {', '.join(CATEGORIES)}."
            )
        it["category"] = category
        it["category_label"] = CATEGORIES[category]


# ---------------------------------------------------------------- covers and derived fields

def load_cover_art():
    scripts = str(Path(__file__).resolve().parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import cover_art
    except ModuleNotFoundError as err:
        if err.name != "cover_art":
            raise
        sys.exit(
            "scripts/cover_art.py is missing. The build needs it to render the covers "
            "(render_day, infer_mood, infer_category). Restore the file from the repository "
            "and run this script again. Nothing was written."
        )
    for name in ("render_day", "infer_mood", "infer_category"):
        if not callable(getattr(cover_art, name, None)):
            sys.exit(f"scripts/cover_art.py has no function {name}(). Nothing was written.")
    return cover_art


def render_covers(cover_art, day, date):
    """Render the covers of one day and return their file names."""
    COVERS.mkdir(parents=True, exist_ok=True)
    try:
        result = cover_art.render_day(copy.deepcopy(day), date, COVERS)
    except Exception as err:  # the build must name the day that broke
        sys.exit(f"cover_art.render_day failed for {date}: {type(err).__name__}: {err}. Nothing was written to data/.")
    count = len(day["items"])
    ok = (
        isinstance(result, dict)
        and isinstance(result.get("hero"), str)
        and isinstance(result.get("items"), list)
        and len(result["items"]) == count
        and all(isinstance(n, str) for n in result["items"])
    )
    if not ok:
        sys.exit(
            f"cover_art.render_day returned an unexpected result for {date}: {result!r}. "
            f"Expected {{'hero': '{date}.svg', 'items': [{count} file names]}}. Nothing was written to data/."
        )
    for name in [result["hero"]] + result["items"]:
        path = COVERS / name
        if "/" in name or "\\" in name or not path.is_file() or path.stat().st_size == 0:
            sys.exit(f"cover_art.render_day reported {name!r} for {date}, but covers/{name} is missing or empty.")
    return result


def set_derived(day, date, issue, covers):
    """Fill issue and the image fields. Existing keys keep their position."""
    day["issue"] = issue
    hero = day.setdefault("hero", {})
    hero["image"] = COVER_BASE + covers["hero"]
    d = dt.date.fromisoformat(date)
    hero["image_alt"] = (
        f"Titelbild der KI-News vom {d.strftime('%d.%m.%Y')}: der KIFlowstate-Ball, {MOOD_ALT[day['mood']]}"
    )
    for it, name in zip(day["items"], covers["items"]):
        it["image"] = COVER_BASE + name


def covers_digest():
    if not COVERS.is_dir():
        return {}
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(COVERS.iterdir()) if p.is_file()}


# ---------------------------------------------------------------- index and legacy outputs

def categories_of(day):
    out = []
    for it in day.get("items") or []:
        if isinstance(it, dict) and it.get("category") and it["category"] not in out:
            out.append(it["category"])
    return out


def extra_summary(day):
    """Index keys that every built day gets, old format or current."""
    out = {
        "item_count": len(day.get("items") or []),
        "image": day["hero"]["image"],
        "mood": day["mood"],
    }
    if day.get("ball_take"):
        out["ball_take"] = day["ball_take"]
    out["issue"] = day["issue"]
    out["backfilled"] = day.get("backfilled") is True
    out["categories"] = categories_of(day)
    return out


def index_entry(day, old_entry, old_format):
    """Index entry of one day, updated in place: existing keys stay, new ones are added."""
    if old_format and old_entry:
        # Old entries are not always derivable from the day file (tags and
        # source counts differ on a few days), so their values are kept.
        entry = dict(old_entry)
        entry["hero"] = dict(entry.get("hero") or {})
        entry["hero"]["image"] = day["hero"]["image"]
        entry["hero"]["image_alt"] = day["hero"]["image_alt"]
    else:
        entry = dict(old_entry or {})
        entry.update({k: day[k] for k in SUMMARY_KEYS if k in day})
        entry["item_count"] = len(day.get("items") or [])
        entry["source_count"] = len(day.get("sources") or [])
    entry.update(extra_summary(day))
    return entry


def legacy_entry(day):
    return {
        "date": day["date"],
        "weekday": day["weekday"],
        "dateLabel": day["date_label"],
        "title": day["title"],
        "summary": day["dek"],
        "file": f"pages/{day['date']}.html",
        "markdownFile": f"news/{day['date']}.md",
        "tags": day["tags"],
        "sources": [
            {"label": s.get("name") or s.get("label") or "", "url": s.get("url", "")}
            for s in day.get("sources") or [] if isinstance(s, dict)
        ],
    }


def render_page(day):
    e = html.escape
    parts = []
    for n, it in enumerate(day["items"], 1):
        sources = " ".join(
            f'<a href="{e(s["url"])}" class="source-pill" target="_blank" rel="noopener">{e(s["name"])} </a>'
            for s in it["sources"]
        )
        tags = " ".join(f'<span class="tag">{e(t)}</span>' for t in it["tags"])
        parts.append(f"""    <article class="news-item">
      <img class="item-cover" src="../covers/{e(day["date"])}-{n}.svg" alt="" width="800" height="450" loading="lazy">
      <p class="category">{e(it["category_label"])}</p>
      <h2>{e(it["title"])}</h2>
      <p class="summary">{e(it["summary"])}</p>
      <div class="why-it-matters">
        <strong>Warum das wichtig ist:</strong>
        <p>{e(it["why_it_matters"])}</p>
      </div>
      <div class="item-meta">
        <div class="sources">{sources}</div>
        <div class="tags-row">{tags}</div>
        <span class="confidence confidence-{e(it["confidence"])}">{e(it["confidence"])}</span>
      </div>
    </article>""")
    body = "\n".join(parts)
    fact = ""
    if isinstance(day.get("fact"), dict):
        fact = (
            f'\n    <p class="fact"><strong>{e(day["fact"]["value"])}</strong> '
            f'<span>{e(day["fact"]["label"])}</span></p>'
        )
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{e(day["title"])}</title>
  <link rel="stylesheet" href="../styles.css">
  <link rel="stylesheet" href="../day.css">
</head>
<body>
  <header>
    <img class="day-cover" src="../covers/{e(day["date"])}.svg" alt="{e(day["hero"]["image_alt"])}" width="1200" height="630">
    <h1>{e(day["date_label"])} · Daily AI News</h1>
    <p class="dek">{e(day["dek"])}</p>
    <p class="ball-take"><strong>Kurz gesagt:</strong> {e(day["ball_take"])}</p>{fact}
  </header>
  <main>
{body}
  </main>
  <footer>
    <a href="../index.html">Zurück zur Übersicht</a>
  </footer>
</body>
</html>
"""


def render_markdown(day):
    lines = [f"# {day['title']}", "", day["dek"], ""]
    if day["summary"] != day["dek"]:
        lines += [day["summary"], ""]
    lines += [f"**Kurz gesagt:** {day['ball_take']}", ""]
    for it in day["items"]:
        sources = ", ".join(f"[{s['name']}]({s['url']})" for s in it["sources"])
        lines += [
            f"## {it['title']}", "",
            it["summary"], "",
            f"**Warum das wichtig ist:** {it['why_it_matters']}", "",
            f"**Quellen:** {sources}", "",
            f"**Tags:** {', '.join(it['tags'])}", "",
        ]
    lines += ["---", "", f"Quelle/API: {day['canonical_url']}", f"Web: {day['web_url']}", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def read_days():
    """Every day file as date -> (day, error). Files with other names are ignored."""
    out = {}
    for path in sorted(DAYS.glob("*.json")):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.stem):
            continue
        try:
            dt.date.fromisoformat(path.stem)
            day = load(path)
            if not isinstance(day, dict):
                raise ValueError("the file must contain one JSON object")
            out[path.stem] = (day, None)
        except (ValueError, UnicodeDecodeError) as err:
            out[path.stem] = (None, f"not a valid day file: {err}")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--date", help="day to build, YYYY-MM-DD")
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    parser.add_argument(
        "--rebuild", action="store_true",
        help="recompute derived fields, covers and the index for every day; editorial text stays as it is",
    )
    args = parser.parse_args()

    if bool(args.date) == args.rebuild:
        sys.exit("Give either --date YYYY-MM-DD or --rebuild.")
    if args.date:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
            sys.exit("--date must be YYYY-MM-DD")
        try:
            dt.date.fromisoformat(args.date)
        except ValueError:
            sys.exit(f"--date {args.date} is not a real calendar date")
        if not (DAYS / f"{args.date}.json").exists():
            sys.exit(f"Missing day file: {rel(DAYS / (args.date + '.json'))}")

    files = read_days()
    targets = sorted(files) if args.rebuild else [args.date]
    if not targets:
        sys.exit(f"No day files in {rel(DAYS)}.")

    # A broken neighbour must not block today's build, but it must be visible.
    readable = {date: day for date, (day, err) in files.items() if err is None}
    if not args.rebuild:
        for date, (_, err) in files.items():
            if err and date != args.date:
                print(f"Warning: {rel(DAYS / (date + '.json'))} skipped, {err}", file=sys.stderr)

    # ---- phase 1: validate everything, write nothing
    built, old_format, failed = {}, {}, {}
    for date in targets:
        raw, err = files[date]
        if err:
            failed[date] = [err]
            continue
        if is_old_format(raw, date):
            problems = check_old_format(raw, date)
            day = copy.deepcopy(raw)
            old_format[date] = True
        else:
            day = normalize(raw, date)
            problems = validate(day, date, readable)
            old_format[date] = False
        if problems:
            failed[date] = problems
        built[date] = day

    if failed:
        for date, problems in failed.items():
            print(f"{len(problems)} problem(s) in {rel(DAYS / (date + '.json'))}:")
            for p in problems:
                print(f"  - {p}")
        if args.rebuild:
            print(f"{len(failed)} of {len(targets)} day files have problems. Fix them and run this script again. Nothing was written.")
        else:
            print("Fix the day file and run this script again. Nothing was written.")
        sys.exit(1)

    if args.check:
        if args.rebuild:
            n_old = sum(old_format.values())
            print(
                f"OK: all {len(targets)} day files pass ({len(targets) - n_old} in the current format, "
                f"{n_old} in the old format, structure only). Nothing written (--check)."
            )
        elif old_format[args.date]:
            print(f"OK: {args.date} is an old-format day and its structure is fine ({len(built[args.date]['items'])} items). Nothing written (--check).")
        else:
            print(f"OK: {args.date} passes all checks ({len(built[args.date]['items'])} items). Nothing written (--check).")
        return

    # ---- phase 2: covers and derived fields
    cover_art = load_cover_art()
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    index_path = ROOT / "data" / "api" / "index.json"
    old_index = load(index_path) if index_path.exists() else {}
    old_entries = {e["date"]: e for e in old_index.get("days", []) if isinstance(e, dict) and e.get("date")}

    if args.rebuild:
        feed_dates = sorted(targets)
        dropped = sorted(set(old_entries) - set(feed_dates))
    else:
        feed_dates = sorted(set(old_entries) | {args.date})
        dropped = []
    issues = {date: n for n, date in enumerate(feed_dates, 1)}

    covers_before = covers_digest()
    for date in targets:
        day = built[date]
        if old_format[date]:
            infer_old_format(cover_art, day, date)
        elif not day["generated_at"]:
            day["generated_at"] = now
        day["issue"] = issues[date]
        set_derived(day, date, issues[date], render_covers(cover_art, day, date))
    covers_changed = covers_digest() != covers_before

    # A day inserted in the past moves every later issue number up by one.
    renumbered = []
    if not args.rebuild:
        for date in feed_dates:
            if date <= args.date:
                continue
            path = DAYS / f"{date}.json"
            later = readable.get(date)
            if later is None or not path.exists():
                continue
            if later.get("issue") != issues[date]:
                later = copy.deepcopy(later)
                later["issue"] = issues[date]
                built[date] = later
                renumbered.append(date)

    # ---- index
    entries = {}
    for date in feed_dates:
        if date in targets:
            entries[date] = index_entry(built[date], old_entries.get(date), old_format[date])
        else:
            entry = dict(old_entries[date])
            if date in renumbered:
                entry["issue"] = issues[date]
            entries[date] = entry
    ordered = [entries[date] for date in sorted(entries, reverse=True)]
    latest_date = ordered[0]["date"]
    latest = built.get(latest_date) or readable.get(latest_date)
    if latest is None:
        sys.exit(f"The newest day in the index, {latest_date}, has no readable day file. Nothing was written to data/.")

    index = {
        "schema_version": "1.0",
        "feed": "kiflowstate-daily-ai-news",
        "title": "DailyNews",
        "description": "Source-basierte tägliche AI-News auf Deutsch.",
        "language": "de",
        "updated_at": old_index.get("updated_at", ""),
        "count": len(ordered),
        "latest_date": latest_date,
        "base_url": BASE_URL,
        "days": ordered,
    }

    # ---- legacy index, pages, markdown (current-format days only; old days keep theirs)
    legacy_path = ROOT / "data" / "news.json"
    legacy = load(legacy_path) if legacy_path.exists() else []
    legacy_by_date = {e.get("date"): e for e in legacy if isinstance(e, dict)}
    texts = {}
    for date in targets:
        day = built[date]
        if old_format[date]:
            # Only fill a hole: an old day that has its page but no legacy entry.
            if date not in legacy_by_date and (ROOT / "pages" / f"{date}.html").exists():
                legacy_by_date[date] = legacy_entry(day)
            continue
        legacy_by_date[date] = legacy_entry(day)
        texts[ROOT / "pages" / f"{date}.html"] = render_page(day)
        texts[ROOT / "news" / f"{date}.md"] = render_markdown(day)
    legacy_out = sorted(legacy_by_date.values(), key=lambda e: e.get("date") or "", reverse=True)

    # ---- write, and move updated_at only when the feed really changed
    changed = []
    for date in sorted(set(targets) | set(renumbered)):
        path = DAYS / f"{date}.json"
        if write_text(path, to_json(built[date])):
            changed.append(rel(path))
    for path, text in texts.items():
        if write_text(path, text):
            changed.append(rel(path))
    if write_text(legacy_path, to_json(legacy_out)):
        changed.append(rel(legacy_path))
    if write_text(ROOT / "data" / "api" / "latest.json", to_json(latest)):
        changed.append("data/api/latest.json")
    index_changed = {k: v for k, v in index.items() if k != "updated_at"} != {
        k: v for k, v in old_index.items() if k != "updated_at"
    }
    if changed or covers_changed or index_changed or not index["updated_at"]:
        index["updated_at"] = now
    if write_text(index_path, to_json(index)):
        changed.append("data/api/index.json")

    for date in dropped:
        print(f"Note: index entry {date} removed, there is no day file for it.")
    if args.rebuild:
        n_old = sum(old_format.values())
        print(
            f"Rebuilt {len(targets)} days ({len(targets) - n_old} in the current format, {n_old} in the old format, "
            f"text untouched). Issues 1 to {len(ordered)}, latest {latest_date}. "
            f"{len(changed)} data and page files changed, covers {'changed' if covers_changed else 'unchanged'}."
        )
    else:
        day = built[args.date]
        kind = "old-format day, derived fields refreshed" if old_format[args.date] else f"{len(day['items'])} items, {len(day.get('sources') or [])} sources"
        note = f" Renumbered {len(renumbered)} later issues." if renumbered else ""
        print(
            f"Built {args.date}: {kind}, issue {day['issue']}.{note} "
            f"Feed now has {index['count']} days, latest {index['latest_date']}."
        )


if __name__ == "__main__":
    main()
