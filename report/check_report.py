"""
Pre-submission checker for the AMDS final report webpage.

Run from inside this folder:   python3 check_report.py

It checks that:
  * every local image / video / link in main_project_web_page.html exists
  * nothing loads from the internet (the page must work offline)
  * no absolute paths like C:\\Users\\... or /Users/... slipped in
  * no [PLACEHOLDER] text or placeholder media are left
"""
import os
import re
import sys
from html.parser import HTMLParser
from urllib.parse import unquote

PAGE = "main_project_web_page.html"
HERE = os.path.dirname(os.path.abspath(__file__))


class Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []      # (tag, attr, value, line)
        self.text = []

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in ("src", "href", "poster") and v:
                self.refs.append((tag, k, v, self.getpos()[0]))

    def handle_data(self, data):
        self.text.append((data, self.getpos()[0]))


def main():
    path = os.path.join(HERE, PAGE)
    if not os.path.exists(path):
        print(f"ERROR: {PAGE} not found. The main page must have exactly this name.")
        sys.exit(1)
    html = open(path, encoding="utf-8").read()
    p = Collector()
    p.feed(html)

    errors, warnings = [], []
    for tag, attr, val, line in p.refs:
        if val.startswith("#") or val.startswith("mailto:"):
            continue
        if re.match(r"^https?://", val):
            # Plain hyperlinks (<a href>) to external pages are fine; resources are not.
            if tag != "a":
                errors.append(f"line {line}: <{tag} {attr}> loads from the internet: {val}")
            else:
                warnings.append(f"line {line}: external link (OK, but won't work offline): {val}")
            continue
        if re.match(r"^([A-Za-z]:\\|/|file:)", val):
            errors.append(f"line {line}: absolute path will break on another computer: {val}")
            continue
        if "[" in val:
            warnings.append(f"line {line}: placeholder link not filled in: {val}")
            continue
        local = os.path.join(HERE, unquote(val.split("#")[0].split("?")[0]))
        if not os.path.exists(local):
            errors.append(f"line {line}: missing file: {val}")
        elif os.path.basename(local) != os.path.basename(val) and os.name != "nt":
            pass
        if "placeholder" in val.lower():
            warnings.append(f"line {line}: still using placeholder media: {val}")

    placeholders = sorted({ln for txt, ln in p.text if re.search(r"\[[^\]]{3,}\]", txt)})
    if placeholders:
        warnings.append(f"[bracketed placeholder] text remains on lines: {placeholders[:25]}"
                        + (" ..." if len(placeholders) > 25 else ""))

    # Case-sensitivity trap: Windows/macOS forgive "Plot.PNG" vs "plot.png"; other machines may not.
    for tag, attr, val, line in p.refs:
        if val.startswith(("#", "http", "mailto:")) or "[" in val:
            continue
        d, f = os.path.split(os.path.join(HERE, unquote(val)))
        if os.path.isdir(d) and f and f not in os.listdir(d) and f.lower() in [x.lower() for x in os.listdir(d)]:
            errors.append(f"line {line}: filename capitalization doesn't match: {val}")

    big = []
    for root, _, files in os.walk(HERE):
        for f in files:
            fp = os.path.join(root, f)
            if os.path.getsize(fp) > 50 * 1024 * 1024:
                big.append(f"{os.path.relpath(fp, HERE)} ({os.path.getsize(fp) / 1e6:.0f} MB)")
    if big:
        warnings.append("large files (consider compressing): " + ", ".join(big))

    print("=" * 60)
    for e in errors:
        print("ERROR   ", e)
    for w in warnings:
        print("WARNING ", w)
    print("=" * 60)
    print(f"{len(errors)} error(s), {len(warnings)} warning(s)")
    if not errors:
        print("No broken local links. Now test it in Firefox on another computer with Wi-Fi OFF.")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
