#!/usr/bin/env python3
"""Rebuild README.md from levidruin.com.

Reads the home page and the category pages (live, or from --site DIR),
fills profile/template.md and writes README.md at the repo root.
On any problem it prints why and exits 0 without touching README.md.
The output depends only on the site and the files in profile/.
"""
import argparse
import html
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://levidruin.com"
CATS = ["school", "teaching", "families", "ai", "games", "personal"]
# live page path for each category (personal lives at /after-hours/)
LIVE_PATH = {"personal": "after-hours"}
MORE = [("families", "Families"), ("teaching", "Teaching"), ("ai", "AI"),
        ("games", "Games"), ("personal", "Personal")]
MIN_WORKS = 60
LATEST_COUNT = 5
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class Bail(Exception):
    pass


def fetch(url):
    last = None
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "profile-readme-builder"})
            with urllib.request.urlopen(req, timeout=20) as r:
                if r.status != 200:
                    raise Bail(f"{url} returned {r.status}")
                return r.read().decode("utf-8")
        except Bail:
            raise
        except Exception as e:  # network trouble, try again
            last = e
    raise Bail(f"could not fetch {url}: {last}")


def read_page(name, site):
    if site:
        p = Path(site) / f"{name}.html"
        try:
            return p.read_text(encoding="utf-8")
        except Exception as e:
            raise Bail(f"could not read {p}: {e}")
    if name == "home":
        return fetch(BASE + "/")
    cat = name[len("cat-"):]
    return fetch(f"{BASE}/{LIVE_PATH.get(cat, cat)}/")


def clean(s):
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


CARD = re.compile(r'<li class="card"[^>]*?data-id="([^"]+)"')
TITLE = re.compile(r'<h[23] class="title"><a class="stretch" href="/work/([^/"]+)/">(.*?)</a></h[23]>', re.S)
SUMMARY = re.compile(r'<p class="summary">(.*?)</p>', re.S)
META = re.compile(r'<p class="meta">(.*?)</p>', re.S)


def parse_cards(page, label):
    marks = list(CARD.finditer(page))
    works = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(page)
        chunk = page[m.start():end]
        slug = m.group(1)
        t, s = TITLE.search(chunk), SUMMARY.search(chunk)
        if not t or not s or t.group(1) != slug:
            raise Bail(f"{label}: card {slug} could not be parsed")
        mm = META.search(chunk)
        meta = clean(mm.group(1)) if mm else ""
        works.append({"slug": slug, "title": clean(t.group(2)),
                      "summary": clean(s.group(1)), "meta": meta,
                      "url": f"{BASE}/work/{slug}/"})
    return works


def month_key(meta):
    """(year, month) from a META like 'Another school · Nov 2026', or None."""
    m = re.search(r"\b(" + "|".join(MONTHS) + r")\s+(\d{4})\s*$", meta or "")
    if not m:
        return None
    return int(m.group(2)), MONTHS.index(m.group(1)) + 1


def date_text(meta):
    m = re.search(r"\b((?:" + "|".join(MONTHS) + r")\s+\d{4})\s*$", meta or "")
    return m.group(1) if m else ""


def line(w, suffix=""):
    body = f"{w['summary']}{suffix}"
    if w.get("url"):
        return f"- [{w['title']}]({w['url']}). {body}"
    return f"- {w['title']}. {body}"


def read_tsv(name):
    p = ROOT / "profile" / name
    rows = []
    for raw in p.read_text(encoding="utf-8").split("\n"):
        if raw.strip():
            rows.append(raw.split("\t"))
    return rows


def build(site):
    template = (ROOT / "profile" / "template.md").read_text(encoding="utf-8")
    groups = {r[0]: r[1] for r in read_tsv("groups.tsv")}
    listed = {r[0]: i for i, r in enumerate(read_tsv("groups.tsv"))}
    group_order = []
    for r in read_tsv("groups.tsv"):
        if r[1] not in group_order:
            group_order.append(r[1])
    extras = []
    for r in read_tsv("extras.tsv"):
        r += [""] * (5 - len(r))
        extras.append({"cat": r[0], "title": r[1], "url": r[2], "summary": r[3], "meta": r[4], "slug": None})
    skip = {l.strip() for l in (ROOT / "profile" / "skip.txt").read_text(encoding="utf-8").split("\n") if l.strip()}

    home = parse_cards(read_page("home", site), "home page")
    by_cat = {}
    for c in CATS:
        cards = parse_cards(read_page(f"cat-{c}", site), f"{c} page")
        if not cards:
            raise Bail(f"the {c} page has no works")
        by_cat[c] = cards

    # wording that replaces the site's one-line summary on this page
    own = dict(read_tsv("summaries.tsv"))
    for w in home + [w for cards in by_cat.values() for w in cards]:
        w["summary"] = own.get(w["slug"], w["summary"])

    # all site works, in the site's order (the home page lists every work)
    allw = {}
    for w in home:
        allw.setdefault(w["slug"], w)
    if len(allw) < MIN_WORKS:
        raise Bail(f"only {len(allw)} works found on the home page, expected at least {MIN_WORKS}")
    count = len(allw)

    # Latest: newest 5 by month; ties keep site order, site works before extras
    dated = [w for w in list(allw.values()) + extras if month_key(w["meta"])]
    dated = sorted(enumerate(dated), key=lambda p: (-month_key(p[1]["meta"])[0] * 12 - month_key(p[1]["meta"])[1], p[0]))
    latest = [line(w, f" ({date_text(w['meta'])})") for _, w in dated[:LATEST_COUNT]]
    latest_md = "## Latest\n\n" + "\n".join(latest)

    # School systems
    school = [w for w in by_cat["school"] if w["slug"] not in skip]
    buckets = {g: [] for g in group_order}
    buckets["For other schools"] = buckets.get("For other schools", [])
    more_systems = []
    for w in school:
        g = groups.get(w["slug"])
        if g is None:
            if re.match(r"(Another school|Any school)\b", w["meta"]):
                g = "For other schools"
            else:
                more_systems.append(w)
                continue
        buckets[g].append(w)
    order = group_order + [g for g in buckets if g not in group_order]
    for g in buckets:  # listed works in groups.tsv order, new ones after, in site order
        buckets[g].sort(key=lambda w: listed.get(w["slug"], len(listed)))
    parts = []
    for g in order:
        if buckets[g]:
            parts.append(f"### {g}\n\n" + "\n".join(line(w) for w in buckets[g]))
    if more_systems:
        parts.append("### More systems\n\n" + "\n".join(line(w) for w in more_systems))
    shown = sum(len(b) for b in buckets.values()) + len(more_systems)
    school_md = f"## School systems ({shown})\n\n" + "\n\n".join(parts)

    # More work
    blocks = []
    for c, name in MORE:
        items = [w for w in by_cat[c] if w["slug"] not in skip]
        items += [e for e in extras if e["cat"] == c]
        if not items:
            continue
        blocks.append(f"<details>\n<summary><b>{name} ({len(items)})</b></summary>\n\n"
                      + "\n".join(line(w) for w in items) + "\n\n</details>")
    more_md = "## More work\n\n" + "\n\n".join(blocks)

    out = (template.replace("{{WORKS_COUNT}}", str(count))
           .replace("{{LATEST}}", latest_md)
           .replace("{{SCHOOL}}", school_md)
           .replace("{{MORE}}", more_md))
    out = out.replace("\u2014", ", ").replace("\u2013", "-")
    out = re.sub(r" +, ", ", ", out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", help="folder with home.html and cat-<name>.html (offline test)")
    args = ap.parse_args()
    try:
        out = build(args.site)
    except Bail as e:
        print(f"README not updated: {e}")
        return 0
    except Exception as e:
        print(f"README not updated: unexpected problem: {e!r}")
        return 0
    target = ROOT / "README.md"
    tmp = ROOT / "README.md.tmp"
    tmp.write_text(out, encoding="utf-8")
    tmp.replace(target)
    print(f"README written ({len(out)} characters)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
