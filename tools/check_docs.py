"""Check the source documents and the assembled manuals without starting the monitor."""
import argparse
import json
from html.parser import HTMLParser
from pathlib import Path
import posixpath
import re
import subprocess
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

import build_docs
import wheel_map

ROOT = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids = set()
        self.links = set()
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id":
                self.ids.add(value)
            elif key in ("href", "src") and value:
                self.links.add(value)


def check_links(files, pages, links, offline=False):
    dirs = {parent.as_posix() for p in files for parent in Path(p).parents}
    errors = set()
    for source, refs in links.items():
        for ref in refs:
            url = urlsplit(ref)
            if url.scheme or url.netloc or (not offline and url.path.startswith("/")):
                continue  # external links or live monitor endpoints
            target = posixpath.normpath(posixpath.join(posixpath.dirname(source),
                                        unquote(url.path))) if url.path else source
            if target not in files and target not in dirs:
                errors.add(f"{source} → {target}")
            elif target in pages and url.fragment and unquote(url.fragment) not in pages[target].ids:
                errors.add(f"{source} → {target}#{url.fragment}")

    return errors


def check_mapping():
    """The printed wiring table and the two passage orders must match the server."""
    text = (ROOT/"docs"/"bmi_windows.md").read_text(encoding="utf-8")
    tables = [[item.strip() for item in line.strip("|").split("|")]
              for line in text.splitlines() if line.startswith("|")]
    cells = json.loads(wheel_map.MAP_FILE.read_text(encoding="utf-8"))["cells"]
    for i, cell in enumerate(cells):
        pins = [str(i+1), str(cell["confirmed_agent"]), cell["bus_A"], cell["bus_B"]]
        places = [f"{4*i+j+1} · {name}" for j, name in enumerate(cell["physical_channels"])]
        if pins + places not in tables:
            yield f"bmi_windows.md — проверьте распайку ячейки {i+1}"
    for direction in ("from_supply", "to_supply"):
        rows = wheel_map.wheel_layout(direction)
        agents = [a for a, _, _ in rows[::4]]
        codes = {a: "".join(str(ch) for ag, ch, _ in rows if a == ag) for a in agents}
        order = " → ".join(map(str, agents))
        if not any(row[1:] == [order, codes[25], codes[22], f"№{agents[-1]}"]
                   for row in tables) or any(codes[a] != codes[22] for a in agents if a != 25):
            yield f"bmi_windows.md — проверьте порядок прохождения {direction}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static", type=Path, help="Также проверить каталог автономной сборки")
    args = parser.parse_args()
    # Keep path spelling case-sensitive on Windows. An ignored local file
    # must not make a link work if the file won't be present on GitHub.
    output = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT)
    files = {p for p in output.decode("utf-8").split("\0") if p and (ROOT/p).is_file()}
    errors = set()
    links = {}
    pages = {}
    for p in sorted(files):
        path = ROOT/p
        if p.startswith("docs/html/") and p.endswith(".html"):
            pages[p] = Page(path.read_text(encoding="utf-8"))
            links[p] = pages[p].links
        elif p.endswith(".md"):
            text = path.read_text(encoding="utf-8")
            links[p] = re.findall(r"!?\[[^\]\n]*\]\(([^\s)]+)\)", text)
        elif p.startswith("docs/") and p.endswith(".svg"):
            try:
                ElementTree.parse(path)
            except ElementTree.ParseError as exc:
                errors.add(f"{p} — {exc}")

    errors.update(check_links(files, pages, links))
    if args.static:
        base = args.static
        kit = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}
        if "index.html" not in kit:
            errors.add(f"{base} — нет index.html")
        demo = {p: Page((base/p).read_text(encoding="utf-8")) for p in kit if p.endswith(".html")}
        if "flow.html" in demo:
            # These fragments select animation presets rather than DOM elements.
            flow = (base/"flow.html").read_text(encoding="utf-8")
            modes = re.search(r"const hashIdx\s*=\s*\{([^}]+)\}\[hashMode\]", flow)
            if modes:
                demo["flow.html"].ids.update(re.findall(r"(\w+)\s*:", modes[1]))
        errors.update(check_links(kit, demo, {p: page.links for p, page in demo.items()}, offline=True))
        print(f"Автономная версия, HTML {len(demo)}")

    errors.update(check_mapping())
    if not wheel_map.OUT.is_file() or wheel_map.OUT.read_text(encoding="utf-8") != wheel_map.render():
        errors.add("Карта устарела. Выполните python tools/wheel_map.py")
    for lang, prefix in (("ru", "docs/html/"), ("en", "docs/html/en/")):
        for name, html in build_docs.site_pages(lang).items():
            path = ROOT/prefix/name
            if not path.is_file() or path.read_text(encoding="utf-8") != re.sub(r"(?m)^[ \t]+$", "", html):
                errors.add(f"{prefix}{name} — выполните python tools/build_docs.py")
    for path in (ROOT/"docs"/"img").iterdir():
        if path.suffix not in (".svg", ".png", ".jpg"):
            continue
        copy = ROOT/"docs"/"html"/"img"/path.name
        if not copy.is_file() or copy.read_bytes() != build_docs.image_bytes(str(path)):
            errors.add(f"img/{path.name} — выполните python tools/build_docs.py")

    for issue in sorted(errors):
        print(issue)
    print(f"Markdown {len(links)-len(pages)}, HTML {len(pages)}, ошибок {len(errors)}")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
