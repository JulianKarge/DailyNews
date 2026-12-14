#!/usr/bin/env python3
"""Check that GitHub Pages really serves what is in the repository.

A Pages deploy can report success and still serve broken files (on
2026-12-13 a dozen files came back with zero bytes). This script downloads
the files the website depends on and compares them, byte for byte, with the
checkout:

    index.html
    data/api/index.json, data/api/latest.json
    the newest day files (--days, default 5) and the covers they point to

Every file is requested twice, without and with gzip, because the two
variants are cached separately and can break separately. The CDN caches for
about ten minutes, so a mismatch is retried (--retries, --wait) before it
counts.

It also checks freshness: the newest day in the live feed may be at most
--max-age-days (default 3) days old, so a stalled daily run gets noticed.

Usage:
    python3 scripts/check_live.py                      files and freshness, with retries
    python3 scripts/check_live.py --retries 1          one attempt, no waiting
    python3 scripts/check_live.py --files-only         skip the freshness check
    python3 scripts/check_live.py --freshness-only     skip the file comparison
    python3 scripts/check_live.py --ref origin/main    compare with a git ref instead of the working tree

Standard library only. Exit status 0 when everything is fine, 1 with a plain
list of what is wrong.
"""

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "https://juliankarge.github.io/DailyNews/"
FIXED_FILES = ["index.html", "data/api/index.json", "data/api/latest.json"]
TEXT_SUFFIXES = {".json", ".html", ".svg", ".js", ".css", ".md", ".txt"}
USER_AGENT = "DailyNews-feed-check"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Repo:
    """Reads the expected bytes, from the working tree or from a git ref."""

    def __init__(self, root, ref=None):
        self.root, self.ref = Path(root), ref

    def read(self, path):
        """Return the acceptable byte versions of a file, or None if it is missing."""
        if self.ref:
            proc = subprocess.run(
                ["git", "-C", str(self.root), "show", f"{self.ref}:{path}"], capture_output=True
            )
            return [proc.stdout] if proc.returncode == 0 else None
        file = self.root / path
        if not file.is_file():
            return None
        data = file.read_bytes()
        versions = [data]
        # A Windows checkout may hold CRLF where the repository (and Pages) has LF.
        if file.suffix.lower() in TEXT_SUFFIXES and b"\r\n" in data:
            versions.append(data.replace(b"\r\n", b"\n"))
        return versions

    def describe(self):
        return f"git ref {self.ref}" if self.ref else f"working tree {self.root}"


def fetch(url, use_gzip, timeout):
    """Return (body, error). The body is decoded when the server sent gzip."""
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip" if use_gzip else "identity",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if "gzip" in (response.headers.get("Content-Encoding") or "").lower():
                try:
                    body = gzip.decompress(body)
                except (OSError, EOFError) as err:
                    return None, f"broken gzip stream ({len(body)} bytes on the wire: {err})"
            return body, None
    except urllib.error.HTTPError as err:
        return None, f"HTTP {err.code}"
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
        return None, f"not reachable ({getattr(err, 'reason', err)})"


def files_to_check(repo, base, days):
    """The list of paths, plus problems found while building it."""
    paths, problems = list(FIXED_FILES), []
    versions = repo.read("data/api/index.json")
    if not versions:
        return paths, ["data/api/index.json: missing in the repository"]
    try:
        index = json.loads(versions[0].decode("utf-8"))
        entries = sorted(index["days"], key=lambda e: e["date"], reverse=True)[:days]
    except (ValueError, KeyError, TypeError) as err:
        return paths, [f"data/api/index.json: the repository copy is not a valid index ({err})"]
    for entry in entries:
        day_path = f"data/api/days/{entry['date']}.json"
        paths.append(day_path)
        day_versions = repo.read(day_path)
        if not day_versions:
            continue  # reported as missing by the comparison
        try:
            day = json.loads(day_versions[0].decode("utf-8"))
        except ValueError as err:
            problems.append(f"{day_path}: the repository copy is not valid JSON ({err})")
            continue
        images = [(day.get("hero") or {}).get("image")]
        images += [it.get("image") for it in day.get("items") or [] if isinstance(it, dict)]
        for url in images:
            if isinstance(url, str) and url.startswith(BASE_URL):
                path = url[len(BASE_URL):]
                if path not in paths:
                    paths.append(path)
            elif url:
                problems.append(f"{day_path}: image URL outside the feed: {url}")
    return paths, problems


def compare(repo, base, path, timeout):
    """Compare one file in both variants. Returns a list of problems."""
    versions = repo.read(path)
    if versions is None:
        return [f"{path}: the feed points to this file, but it is missing in the repository"]
    wanted = {sha(v): len(v) for v in versions}
    size = len(versions[-1])
    problems = []
    for use_gzip in (False, True):
        label = f"{path} ({'gzip' if use_gzip else 'plain'})"
        body, error = fetch(base + path, use_gzip, timeout)
        if error:
            problems.append(f"{label}: {error}")
        elif not body and size:
            problems.append(f"{label}: served empty (0 bytes), repository has {size} bytes")
        elif sha(body) not in wanted:
            problems.append(
                f"{label}: content differs from the repository "
                f"(served {len(body)} bytes, sha256 {sha(body)[:12]}; "
                f"repository {size} bytes, sha256 {sha(versions[-1])[:12]})"
            )
    return problems


def check_files(repo, base, days, retries, wait, timeout):
    paths, setup_problems = files_to_check(repo, base, days)
    print(f"Comparing {len(paths)} files at {base} with {repo.describe()}, each plain and with gzip.")
    pending, problems = paths, []
    for attempt in range(1, retries + 1):
        problems, still, unreachable = [], [], 0
        for n, path in enumerate(pending):
            found = compare(repo, base, path, timeout)
            if found:
                problems += found
                still.append(path)
            # Do not wait for a time-out on every single file when the site is down.
            unreachable = unreachable + 1 if any("not reachable" in p for p in found) else 0
            if unreachable == 3 and n + 1 < len(pending):
                rest = pending[n + 1:]
                problems.append(f"the site is not reachable, {len(rest)} more file(s) not checked in this attempt")
                still += rest
                break
        if not problems:
            break
        pending = still
        if attempt < retries:
            print(f"Attempt {attempt} of {retries}: {len(problems)} problem(s) in {len(pending)} file(s), next try in {wait} s.")
            sys.stdout.flush()
            time.sleep(wait)
    return len(paths), setup_problems + problems


def today_in_germany():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    except Exception:  # no time zone data on this machine
        return dt.datetime.now(dt.timezone.utc).date()


def check_freshness(repo, base, max_age, today, timeout):
    """Returns (summary line, problems). The live index decides, not the checkout."""
    source = "live feed"
    body, error = fetch(base + "data/api/index.json", False, timeout)
    latest = None
    if not error:
        try:
            latest = json.loads(body.decode("utf-8"))["latest_date"]
        except (ValueError, KeyError, TypeError):
            error = "not a valid index"
    if latest is None:
        source = "repository (the live index could not be read: " + str(error) + ")"
        versions = repo.read("data/api/index.json")
        try:
            latest = json.loads(versions[0].decode("utf-8"))["latest_date"]
        except (ValueError, KeyError, TypeError, IndexError):
            return "", ["freshness: neither the live index nor the repository index names a newest day"]
    try:
        age = (today - dt.date.fromisoformat(latest)).days
    except (ValueError, TypeError):
        return "", [f"freshness: latest_date {latest!r} is not a date"]
    line = f"Newest day {latest}, {age} day(s) old, limit {max_age} ({source})."
    if age > max_age:
        return line, [
            f"feed is stale: the newest day is {latest}, {age} days old, the limit is {max_age}. "
            "The daily run has probably stalled."
        ]
    return line, []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default=BASE_URL, help="site to check (default: the live feed)")
    parser.add_argument("--root", default=str(ROOT), help="repository checkout to compare with")
    parser.add_argument("--ref", help="compare with this git ref (for example origin/main) instead of the working tree")
    parser.add_argument("--days", type=int, default=5, help="how many of the newest day files to check (default 5)")
    parser.add_argument("--retries", type=int, default=6, help="attempts before a mismatch counts (default 6)")
    parser.add_argument("--wait", type=int, default=120, help="seconds between attempts (default 120)")
    parser.add_argument("--timeout", type=int, default=30, help="seconds per request (default 30)")
    parser.add_argument("--max-age-days", type=int, default=3, help="oldest allowed newest day (default 3)")
    parser.add_argument("--today", help="override today's date, YYYY-MM-DD (for tests)")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--files-only", action="store_true", help="compare files, skip the freshness check")
    only.add_argument("--freshness-only", action="store_true", help="check freshness, skip the file comparison")
    args = parser.parse_args(argv)

    base = args.base if args.base.endswith("/") else args.base + "/"
    repo = Repo(args.root, args.ref)
    problems, ok_lines = [], []

    if not args.freshness_only:
        count, found = check_files(repo, base, args.days, max(1, args.retries), max(0, args.wait), args.timeout)
        problems += found
        if not found:
            ok_lines.append(f"{count} files served correctly, plain and with gzip.")
    if not args.files_only:
        today = dt.date.fromisoformat(args.today) if args.today else today_in_germany()
        line, found = check_freshness(repo, base, args.max_age_days, today, args.timeout)
        problems += found
        if line and not found:
            ok_lines.append(line)

    if problems:
        lines = [f"{len(problems)} problem(s) with {base}:"] + [f"  - {p}" for p in problems]
    else:
        lines = ["OK: " + " ".join(ok_lines)]
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
