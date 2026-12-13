#!/usr/bin/env python3
"""Build the DailyNews feed from one day file.

The news agent writes exactly one file, data/api/days/YYYY-MM-DD.json, with
the editorial fields only. This script fills in every derived field, checks
the day against the editorial rules, and regenerates everything else:

    data/api/days/DATE.json   normalized in place
    data/api/index.json       entry for DATE added or replaced
    data/api/latest.json      copy of the newest day
    data/news.json            legacy index, entry for DATE added or replaced
    pages/DATE.html           static day page
    news/DATE.md              markdown archive

Usage:
    python3 scripts/build_feed.py --date 2026-12-14
    python3 scripts/build_feed.py --date 2026-12-14 --check   (validate only)

Standard library only. Exits with status 1 and a list of problems when the
day file breaks a rule; nothing is written in that case.
"""

import argparse
import datetime as dt
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DAYS = ROOT / "data" / "api" / "days"
BASE_URL = "https://juliankarge.github.io/DailyNews/"
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
DEFAULT_ACCENT = "#3369f2"

MIN_ITEMS, MAX_ITEMS = 2, 4
DUPLICATE_LOOKBACK_DAYS = 21

SUMMARY_KEYS = [
    "id", "date", "weekday", "date_label", "title", "dek", "language", "status",
    "tags", "hero", "canonical_url", "web_url",
]
HYPE_WORDS = [
    "revolutionär", "disruptiv", "game-changer", "gamechanger", "next-level",
    "bahnbrechend", "ai-powered",
]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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


def normalize(day, date):
    """Fill every derived field so the agent only writes editorial content."""
    d = dt.date.fromisoformat(date)
    weekday = WEEKDAYS[d.weekday()]
    label = f"{weekday}, {d.strftime('%d.%m.%Y')}"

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
        items.append({
            "title": clean(raw.get("title", "")),
            "summary": clean(raw.get("summary", "")),
            "why_it_matters": clean(raw.get("why_it_matters", "")),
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

    hero = day.get("hero") if isinstance(day.get("hero"), dict) else {}
    return {
        "schema_version": "1.0",
        "id": date,
        "date": date,
        "weekday": weekday,
        "date_label": label,
        "title": f"Daily AI News, {label}",
        "dek": clean(day.get("dek", "")),
        "summary": clean(day.get("summary", "")) or clean(day.get("dek", "")),
        "language": "de",
        "status": "published",
        "generated_at": day.get("generated_at")
        or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tags": tags,
        "hero": {
            "topic": clean(hero.get("topic", "")) or clean(day.get("dek", "")),
            "accent": hero.get("accent") or DEFAULT_ACCENT,
            "image_alt": f"Abstrakte KI-News-Karte für {label}",
        },
        "canonical_url": f"{BASE_URL}data/api/days/{date}.json",
        "web_url": f"{BASE_URL}pages/{date}.html",
        "items": items,
        "sources": all_sources,
    }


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
    lowered = text.lower()
    for word in HYPE_WORDS:
        if word in lowered:
            problems.append(f"{where}: uses the banned hype word '{word}'")


def validate(day, date):
    problems = []
    check_prose(problems, "dek", day["dek"], 60, 320)
    check_prose(problems, "summary", day["summary"], 60, 500)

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
    for path in sorted(DAYS.glob("*.json")):
        try:
            other_date = dt.date.fromisoformat(path.stem)
        except ValueError:
            continue
        if other_date >= target or (target - other_date).days > DUPLICATE_LOOKBACK_DAYS:
            continue
        other = load(path)
        old_urls = {s.get("url") for it in other.get("items", []) for s in it.get("sources", [])}
        old_titles = {it.get("title", "").strip().lower() for it in other.get("items", [])}
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                continue
            if it["source"]["url"] in old_urls:
                problems.append(f"items[{i}]: main source was already used on {path.stem}, pick a new story")
            if it["title"].strip().lower() in old_titles:
                problems.append(f"items[{i}]: same title as an item on {path.stem}")
    return problems


def summary_of(day):
    out = {k: day[k] for k in SUMMARY_KEYS if k in day}
    out["item_count"] = len(day.get("items", []))
    out["source_count"] = len(day.get("sources", []))
    return out


def build_index(day):
    """Add or replace one day in the index. Older entries stay as they are."""
    path = ROOT / "data" / "api" / "index.json"
    old = load(path) if path.exists() else {}
    entries = [e for e in old.get("days", []) if e.get("date") != day["date"]]
    entries.append(summary_of(day))
    entries.sort(key=lambda e: e["date"], reverse=True)
    latest_date = entries[0]["date"]
    latest = day if latest_date == day["date"] else load(DAYS / f"{latest_date}.json")
    index = {
        "schema_version": "1.0",
        "feed": "kiflowstate-daily-ai-news",
        "title": "DailyNews",
        "description": "Source-basierte tägliche AI-News auf Deutsch.",
        "language": "de",
        "updated_at": latest.get("generated_at", ""),
        "count": len(entries),
        "latest_date": latest_date,
        "base_url": BASE_URL,
        "days": entries,
    }
    return index, latest


def update_legacy(day):
    path = ROOT / "data" / "news.json"
    entries = load(path) if path.exists() else []
    entry = {
        "date": day["date"],
        "weekday": day["weekday"],
        "dateLabel": day["date_label"],
        "title": day["title"],
        "summary": day["dek"],
        "file": f"pages/{day['date']}.html",
        "markdownFile": f"news/{day['date']}.md",
        "tags": day["tags"],
        "sources": [{"label": s["name"], "url": s["url"]} for s in day["sources"]],
    }
    entries = [e for e in entries if e.get("date") != day["date"]] + [entry]
    entries.sort(key=lambda e: e.get("date", ""), reverse=True)
    dump(path, entries)


def render_page(day):
    e = html.escape
    parts = []
    for it in day["items"]:
        sources = " ".join(
            f'<a href="{e(s["url"])}" class="source-pill" target="_blank" rel="noopener">{e(s["name"])} </a>'
            for s in it["sources"]
        )
        tags = " ".join(f'<span class="tag">{e(t)}</span>' for t in it["tags"])
        parts.append(f"""    <article class="news-item">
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
    <h1>{e(day["date_label"])} · Daily AI News</h1>
    <p class="dek">{e(day["dek"])}</p>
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


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--date", required=True, help="day to build, YYYY-MM-DD")
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    args = parser.parse_args()

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        sys.exit("--date must be YYYY-MM-DD")
    day_path = DAYS / f"{args.date}.json"
    if not day_path.exists():
        sys.exit(f"Missing day file: {day_path.relative_to(ROOT)}")

    try:
        raw = load(day_path)
    except json.JSONDecodeError as err:
        sys.exit(f"{day_path.relative_to(ROOT)} is not valid JSON: {err}")
    if not isinstance(raw, dict):
        sys.exit("The day file must contain one JSON object.")

    day = normalize(raw, args.date)
    problems = validate(day, args.date)
    if problems:
        print(f"{len(problems)} problem(s) in {day_path.relative_to(ROOT)}:")
        for p in problems:
            print(f"  - {p}")
        print("Fix the day file and run this script again. Nothing was written.")
        sys.exit(1)

    if args.check:
        print(f"OK: {args.date} passes all checks ({len(day['items'])} items). Nothing written (--check).")
        return

    dump(day_path, day)
    index, latest = build_index(day)
    dump(ROOT / "data" / "api" / "index.json", index)
    dump(ROOT / "data" / "api" / "latest.json", latest)
    update_legacy(day)
    (ROOT / "pages").mkdir(exist_ok=True)
    (ROOT / "pages" / f"{args.date}.html").write_text(render_page(day), encoding="utf-8")
    (ROOT / "news").mkdir(exist_ok=True)
    (ROOT / "news" / f"{args.date}.md").write_text(render_markdown(day), encoding="utf-8")

    print(
        f"Built {args.date}: {len(day['items'])} items, {len(day['sources'])} sources. "
        f"Feed now has {index['count']} days, latest {index['latest_date']}."
    )


if __name__ == "__main__":
    main()
