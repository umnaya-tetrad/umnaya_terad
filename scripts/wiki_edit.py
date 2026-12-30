"""Optimistic Markdown edits, serialized publication and crash recovery for a shared checkout."""
from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
WIKI = ROOT / "wiki"
STATE = ROOT / "team/local/wiki-edits"
PENDING = STATE / "pending.json"
ROLES = ("hq", "engineering", "qa", "ux", "research", "vision", "tools")
SLUG = r"[a-z0-9][a-z0-9-]*"


def content(path):
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as f:
        temp = Path(f.name)
        try:
            f.write(text.encode("utf8"))
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, data):
    atomic(path, json.dumps(data, ensure_ascii=False))


def recover():
    if not PENDING.exists():
        return
    transaction = json.loads(content(PENDING))
    writes = []
    for name, old, new in transaction["changes"]:
        if not re.fullmatch(r"(?:local/)?(?:pages/" + SLUG + r"|INDEX|LOG)\.md", name):
            raise ValueError("Invalid pending path")
        target = WIKI / name
        if target.resolve() != target or content(target) not in (old, new):
            raise ValueError("Pending change diverged. Inspect manually: " + name)
        writes.append((target, new))
    key = transaction["key"]
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid edit key")
    for path, text in writes:
        if content(path) != text:
            atomic(path, text)
    atomic(STATE / key / "done", "ok\n")
    PENDING.unlink()


@contextmanager
def locked(timeout=60):
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "writer.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"0")
            f.flush()
        deadline = time.monotonic() + timeout
        while True:
            f.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Wiki busy. Retry with the same draft.")
                time.sleep(0.08)
        # The OS releases the lock on close, including after process death.
        recover()
        yield


def location(meta):
    if not re.fullmatch(SLUG, meta["page"]) or meta["role"] not in ROLES:
        raise ValueError("Invalid topic or role")
    folder = WIKI / "local" if meta["local"] else WIKI
    page = folder / "pages" / (meta["page"] + ".md")
    if page.resolve() != page:
        raise ValueError("Invalid page path")
    return folder, page


def begin(args):
    meta = dict(page=args.page, local=args.local, role=args.role)
    _, page = location(meta)
    key = uuid4().hex
    draft = STATE / key
    with locked():
        base = content(page)
        if not base and not args.new:
            raise ValueError("Unknown page. To create one use --new.")
        if base and args.new:
            raise ValueError("Page exists. Run begin without --new.")
        draft.mkdir()
        save(draft / "meta.json", meta)
        atomic(draft / "base.md", base)
        atomic(draft / "draft.md", base or content(WIKI / "TEMPLATE.md"))
    print(key, (draft / "draft.md").relative_to(ROOT).as_posix())


def merge(draft, latest, base, proposed):
    if proposed == base or latest == proposed:
        return latest
    if latest == base:
        return proposed
    atomic(draft / "latest.md", latest)
    if base and latest:
        # Editors may save a draft with CRLF even when the baseline uses LF.
        atomic(draft / "normalized.md", proposed)
        result = subprocess.run(
            ["git", "merge-file", "-p", "latest.md", "base.md", "normalized.md"],
            cwd=draft, capture_output=True)
        if result.returncode == 0:
            return result.stdout.decode("utf8").replace("\r\n", "\n")
    raise ValueError("Overlapping edits. Shared text unchanged. Read latest.md, begin a fresh draft "
                     "and reconcile it with draft.md. Never publish conflict markers.")


def publish(args, check, private):
    if not re.fullmatch("[0-9a-f]{32}", args.key):
        raise ValueError("Invalid draft key")
    draft = STATE / args.key
    summary = args.summary.strip()
    if not summary or len(summary) > 250 or re.search(r"[\n\r\[\]<>]", summary):
        raise ValueError("Provide a short single-line summary without markup")
    day = date.fromisoformat(args.date).isoformat()
    with locked():
        if (draft / "done").exists():
            print("Already applied")
            return
        meta = json.loads(content(draft / "meta.json"))
        folder, page = location(meta)
        base, proposed = content(draft / "base.md"), content(draft / "draft.md")
        latest = content(page)
        body = merge(draft, latest, base, proposed).rstrip() + "\n"
        if body == latest.rstrip() + "\n":
            print("No changes")
            return
        if (not body.startswith("# ") or re.search(r"^(?:<<<<<<<|=======|>>>>>>>)", body, re.M)
                or not re.search(r"^Сверено — \d{4}-\d\d-\d\d", body, re.M)
                or "## Источники\n" not in body or "## Связи\n" not in body):
            raise ValueError("Use the wiki template, with a date, sources and related pages")
        label = body.splitlines()[0][2:].strip()
        if not label or re.search(r"[\[\]|<>]", label):
            raise ValueError("Use a plain title")
        link = f"[{label}](pages/{page.name})"
        log, index = folder / "LOG.md", folder / "INDEX.md"
        old_log = content(log) or "# Журнал знаний\n"
        head, _, tail = old_log.partition("\n")
        entry = f"## {day} · {meta['role']}\n\n{link} — {summary}"
        changes = {page: body, log: f"{head}\n\n{entry}\n\n{tail.lstrip()}"}
        if not latest:
            current = content(index) or "# Локальные знания\n"
            changes[index] = current.rstrip() + "\n\n- " + link + "\n"
        if private.search(body + "\n" + summary):
            raise ValueError("Possible private data. Redact before saving.")
        if not meta["local"] and check(changes):
            raise ValueError("Preflight failed. Shared text unchanged.")
        save(PENDING, {"key": args.key, "changes": [
            [p.relative_to(WIKI).as_posix(), content(p), text] for p, text in changes.items()]})
        recover()
        print("Saved", page.relative_to(ROOT).as_posix())


def commands(parser):
    start = parser.add_parser("begin")
    start.add_argument("role", choices=ROLES)
    start.add_argument("page")
    start.add_argument("--new", action="store_true")
    start.add_argument("--local", action="store_true")
    finish = parser.add_parser("publish")
    finish.add_argument("key")
    finish.add_argument("--summary", required=True)
    finish.add_argument("--date", default=date.today().isoformat())
