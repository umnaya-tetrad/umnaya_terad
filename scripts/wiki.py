"""Offline search and portability checks for the shared SmartNote wiki (Python 3.9+)."""
import argparse
import datetime
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit
from wiki_catalog import inventory, render, write_catalog
import wiki_edit

ROOT = Path(__file__).resolve().parents[1]
WIKI = ROOT / "wiki"
PAGES = WIKI / "pages"
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\n]+)\)")
PRIVATE = re.compile(
    r"(?i)(?:\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b|"
    r"\b[a-z]:[\\/]|/(?:home|Users)/|file://|codex://|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|"
    r'["\x27]?(?:threadId|projectId|hostId)["\x27]?\s*[:=]\s*["\x27][^"\x27\s]+|'
    r"(?:password|пароль|api[_-]?key)\s*[:=]\s*\S+|Bearer\s+\S{8,})"
)


def read(path):
    return path.read_text(encoding="utf-8-sig")


def shared():
    for parent in (WIKI, ROOT / "team", ROOT / ".agents" / "skills"):
        for path in parent.rglob("*"):
            if path.relative_to(parent).parts[0] != "local" and path.is_file():
                yield path


def check(changes=None):
    changes = changes or {}
    issues = []
    if (ROOT / ".git").exists() and subprocess.check_output(
        ["git", "ls-files", "--", "team/local", "wiki/local", "team/threads.json"], cwd=ROOT
    ):
        issues.append("Private team/wiki files in the Git index")
    catalog = WIKI / "CATALOG.md"
    if not catalog.exists() or read(catalog) != render():
        issues.append("Refresh wiki/CATALOG.md with python scripts/wiki.py catalog")
    index = changes.get(WIKI / "INDEX.md") or read(WIKI / "INDEX.md")
    articles = sorted(set(PAGES.glob("*.md")) | {p for p in changes if p.parent == PAGES})
    if not articles:
        issues.append("wiki/pages: missing articles")
    for path in sorted(set(shared()) | set(changes)):
        name = path.relative_to(ROOT).as_posix()
        if path.is_symlink() or path.suffix not in {".md", ".yaml", ".json"}:
            issues.append(f"{name}: unexpected file, inspect before sharing")
            continue
        body = changes[path] if path in changes else read(path)
        for i, line in enumerate(body.splitlines(), 1):
            if PRIVATE.search(line):
                issues.append(f"{name}:{i}: possible local or private data")
        for raw in LINK.findall(body):
            link = urlsplit(raw)
            if link.scheme or not link.path:
                continue
            target = (path.parent / unquote(link.path)).resolve()
            if (not target.is_relative_to(ROOT) or (not target.exists() and target not in changes)
                    or any(target.is_relative_to(ROOT / folder / "local") for folder in ("wiki", "team"))):
                issues.append(f"{name}: missing or non-portable reference")
        if not path.is_relative_to(PAGES):
            continue
        if path.parent != PAGES or not re.fullmatch(r"[a-z0-9-]+\.md", path.name):
            issues.append(f"{name}: use a flat page name")
        if f"pages/{path.name}" not in LINK.findall(index):
            issues.append(f"{name}: not in INDEX.md")
        date = re.search(r"^Сверено — (\d{4}-\d\d-\d\d)", body, re.M)
        try:
            datetime.date.fromisoformat(date[1] if date else "")
        except ValueError:
            issues.append(f"{name}: missing or invalid date")
        sources, _, related = body.partition("\n## Связи\n")
        sources = sources.partition("\n## Источники\n")[2]
        if not any(x.startswith("../../") and (path.parent / x.split("#")[0]).is_file()
                   and not (path.parent / x.split("#")[0]).resolve().is_relative_to(WIKI)
                   for x in LINK.findall(sources)):
            issues.append(f"{name}: expected a repository source outside wiki")
        if not any((path.parent / x.split("#")[0]).resolve() in articles
                   and (path.parent / x.split("#")[0]).resolve() != path for x in LINK.findall(related)):
            issues.append(f"{name}: link a related page")
    for issue in issues:
        print(issue, file=sys.stderr)
    if not issues:
        if not changes:
            print(f"PASS: {len(articles)} articles, index, sources, cross-links and portability checks")
    return int(bool(issues))


def search(query, base=None, limit=12):
    terms = query.casefold().split()
    if not terms:
        return 1
    results = []
    pages = [(p, p.relative_to(ROOT).as_posix(), "Обзор", read(p), None) for p in sorted(PAGES.glob("*.md"))]
    if base:
        pages.extend((p, p.relative_to(ROOT).as_posix(), "Локально", read(p), None)
                     for p in sorted((WIKI / "local/pages").glob("*.md")))
    for path, name, group, body, alias in [*pages, *inventory(base)]:
        if alias:
            continue
        lines = body.splitlines()
        hits = [(sum(term in line.casefold() for term in terms), i, line)
                for i, line in enumerate(lines, 1)]
        matching = [point for point in hits if point[0]]
        if matching:
            best, number, snippet = max(matching, key=lambda x: x[0])
            preview = ""
            if group == "Обзор" and not PRIVATE.search(snippet):
                preview = "\n  " + snippet[:260]
            results.append((best, group == "Обзор", len(matching), f"{name}:{number} · {group}{preview}"))
    for _, _, _, result in sorted(results, reverse=True)[:limit]:
        print(result)
    if not results:
        print("Совпадений нет. Проверьте wiki/INDEX.md и первичные материалы.")
    return int(not results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check")
    wiki_edit.commands(commands)
    finder = commands.add_parser("search")
    finder.add_argument("query", nargs="+")
    finder.add_argument("--limit", type=int, default=12)
    for command in (finder, commands.add_parser("catalog")):
        command.add_argument("--workspace", type=Path, help="Include local Markdown from a separate project folder")
    args = parser.parse_args()
    try:
        if args.action == "begin":
            wiki_edit.begin(args)
        elif args.action == "publish":
            wiki_edit.publish(args, check, PRIVATE)
        elif args.action == "check":
            with wiki_edit.locked():
                sys.exit(check())
        else:
            base = args.workspace.resolve() if args.workspace else None
            with wiki_edit.locked():
                if args.action == "catalog":
                    write_catalog(base)
                else:
                    sys.exit(search(" ".join(args.query), base, args.limit))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
