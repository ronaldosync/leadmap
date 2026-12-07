"""Build a static docs site for Vercel hosting (standard library only).

Reads docs/*.md, docs/recipes/*.md and the root README.md, and writes
self-contained HTML pages into public/ (gitignored). Run:
    python3 scripts/build_docs.py
"""
import html
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "public")

PAGES = [
    ("docs/README.md", "index.html"),
    ("docs/google-maps-email-scraper.md", "google-maps-email-scraper.html"),
    ("docs/google-maps-scraper-python.md", "google-maps-scraper-python.html"),
    ("docs/google-maps-scraper-no-api-key.md", "google-maps-scraper-no-api-key.html"),
    ("docs/scrape-google-maps-leads-with-claude-code.md", "scrape-google-maps-leads-with-claude-code.html"),
    ("docs/best-google-maps-scrapers.md", "best-google-maps-scrapers.html"),
    ("docs/recipes/dentist-leads.md", "recipes/dentist-leads.html"),
    ("docs/recipes/roofing-contractor-leads.md", "recipes/roofing-contractor-leads.html"),
    ("docs/recipes/restaurant-leads.md", "recipes/restaurant-leads.html"),
    ("README.md", "kit-readme.html"),
]

CSS = (
    "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:800px;"
    "margin:0 auto;padding:24px;color:#1a1a1a;line-height:1.6}"
    "pre{background:#f4f4f5;padding:12px;overflow:auto;border-radius:8px}"
    "code{font-family:ui-monospace,Consolas,monospace}"
    "p code,li code,td code{background:#f4f4f5;padding:1px 5px;border-radius:4px}"
    "table{border-collapse:collapse;width:100%;margin:16px 0}"
    "th,td{border:1px solid #d4d4d8;padding:8px;text-align:left}"
    "th{background:#f4f4f5}nav{margin-bottom:24px;font-size:14px}"
    "a{color:#1d4ed8}h1,h2,h3{line-height:1.25}"
)


def slugify(text):
    s = re.sub(r"<[^>]+>", "", text).lower()
    s = re.sub(r"[^a-z0-9 _-]", "", s).replace(" ", "-")
    return re.sub(r"-+", "-", s).strip("-")


GITHUB = "https://github.com/ronaldosync/leadmap/blob/master"

SITE = {src: dest for src, dest in PAGES}
SRC_DIR = ""  # repo-relative source dir of the page being converted (set in build)


def rewrite_link(target, page_dir):
    """A .md link becomes the matching generated page (relative); a file outside
    the site (SETUP.md, LICENSE, ...) points at GitHub instead."""
    if re.match(r"^(https?://|mailto:|#)", target):
        return target
    path, sep, anchor = target.partition("#")
    if not path.endswith(".md"):
        if path and not path.startswith("/") and os.path.exists(os.path.join(ROOT, os.path.normpath(os.path.join(SRC_DIR, path)))):
            return f"{GITHUB}/{os.path.normpath(os.path.join(SRC_DIR, path)).replace(os.sep, '/')}" + (sep + anchor if sep else "")
        return target
    repo_path = os.path.normpath(os.path.join(SRC_DIR, path)).replace(os.sep, "/")
    dest = SITE.get(repo_path)
    if dest is None:
        return f"{GITHUB}/{repo_path}" + (sep + anchor if sep else "")
    rel = os.path.relpath(dest, page_dir or ".").replace(os.sep, "/")
    return rel + (sep + anchor if sep else "")


def inline(text, page_dir):
    out = html.escape(text)
    out = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)",
                 lambda m: f'<img alt="{m.group(1)}" src="{rewrite_link(m.group(2), page_dir)}">', out)
    out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)",
                 lambda m: f'<a href="{rewrite_link(m.group(2), page_dir)}">{m.group(1)}</a>', out)
    out = re.sub(r"`([^`]+)`", lambda m: f"<code>{m.group(1)}</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    return re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", out)


def md_to_html(src, page_dir):
    lines, i, out = src.split("\n"), 0, []
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            buf, i = [], i + 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i])
                i += 1
            out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
            i += 1
        elif (m := re.match(r"^(#{1,3})\s+(.*)", line)):
            out.append(f"<h{len(m.group(1))} id=\"{slugify(m.group(2))}\">{inline(m.group(2), page_dir)}</h{len(m.group(1))}>")
            i += 1
        elif line.strip() == "---":
            out.append("<hr>")
            i += 1
        elif line.startswith(">"):
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                buf.append(lines[i][1:].strip())
                i += 1
            out.append("<blockquote>" + inline(" ".join(buf), page_dir) + "</blockquote>")
        elif re.match(r"^(\s*)[-*]\s+", line):
            buf = []
            while i < len(lines) and re.match(r"^(\s*)[-*]\s+", lines[i]):
                buf.append(re.sub(r"^(\s*)[-*]\s+", "", lines[i]))
                i += 1
            out.append("<ul>" + "".join(f"<li>{inline(b, page_dir)}</li>" for b in buf) + "</ul>")
        elif line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            out.append("<table><thead><tr>" + "".join(f"<th>{inline(c, page_dir)}</th>" for c in cells) + "</tr></thead><tbody>")
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                out.append("<tr>" + "".join(f"<td>{inline(c, page_dir)}</td>" for c in cells) + "</tr>")
                i += 1
            out.append("</tbody></table>")
        elif line.strip():
            buf = []
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,3}\s|```|>|(\s*)[-*]\s+|\|)", lines[i]):
                buf.append(lines[i].strip())
                i += 1
            out.append("<p>" + inline(" ".join(buf), page_dir) + "</p>")
        else:
            i += 1
    return "\n".join(out)


def build():
    global SRC_DIR
    os.makedirs(OUT, exist_ok=True)
    for src_rel, dest_rel in PAGES:
        SRC_DIR = os.path.dirname(src_rel).replace(os.sep, "/")
        with open(os.path.join(ROOT, src_rel), encoding="utf-8") as f:
            src = f.read()
        page_dir = os.path.dirname(dest_rel).replace(os.sep, "/")
        page_dir = "" if page_dir == "." else page_dir
        m = re.search(r"^#\s+(.*)", src, re.M)
        title = html.escape(m.group(1).strip() if m else dest_rel)
        home = "index.html" if page_dir else "index.html"
        back = ("../" if page_dir else "") + home
        body = md_to_html(src, page_dir)
        page = (f"<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
                f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                f"<title>{title} - Google Maps Scraper Kit</title>\n<style>{CSS}</style>\n</head>\n<body>\n"
                f"<nav><a href=\"{back}\">Guides and recipes</a></nav>\n{body}\n</body>\n</html>\n")
        dest = os.path.join(OUT, dest_rel)
        os.makedirs(os.path.dirname(dest) or OUT, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(page)
        print(f"wrote {dest_rel}")


if __name__ == "__main__":
    build()
