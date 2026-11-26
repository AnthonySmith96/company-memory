#!/usr/bin/env python3
"""company-memory: git-native shared memory for coding agents.

One fact lives in one canonical document. Every agent (Claude Code, Codex, Gemini/Antigravity…)
starts each session from the same synced state, reads only what the task needs, and leaves
decisions and open work in writing. The chat is disposable; the repo is the memory.

Commands (run from inside the brain repo):
  start                 safe git sync + what is current (use as the SessionStart hook)
  status                what is current: open work, recent decisions, touched docs, warnings
  find "query"          rank documents for a query (lexical, deterministic, no network)
  context "task" [--target path]   what to read before doing a task
  build                 regenerate memory/INDEX.md from memory/config.json
  check                 validate links, authorities, instruction file, freshness
  scan --staged|--all   block keys, credential files and private terms (pre-commit hook)
  eval                  measure find() against memory/retrieval_cases.json
  init <dir>            scaffold a new brain (run from the company-memory checkout)

Standard library only. Python 3.10+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

__version__ = "0.1.0"

CONFIG_REL = "memory/config.json"
INDEX_REL = "memory/INDEX.md"
EXCLUSIONS_LOCAL = ".memory-exclusions"
DEFAULTS = {
    "instructions_file": "AGENTS.md",
    "instruction_links": ["CLAUDE.md", "GEMINI.md"],
    # Smallest per-file rules limit among supported agents (Antigravity truncates at 24 000 bytes).
    "instruction_budget_bytes": 24000,
    "stale_after_days": 30,
    "pending_file": "PENDING.md",
    "decisions_file": "DECISIONS.md",
    "recent_decision_days": 14,
    "recent_doc_days": 7,
    "status_max_chars": 9000,
    "authorities": [],
    "aliases": {},
    "task_routes": [],
    "retrieval": {"cases": "memory/retrieval_cases.json", "min_recall_at_3": 0.8, "min_abstention": 1.0},
    # Words written in the documents, so a brain can be kept in any language.
    "labels": {
        "status": "Status",
        "reviewed": "Reviewed",
        "closed_heading": "## Closed",
        "closed_states": ["DONE", "DROPPED", "CLOSED"],
        # written status -> canonical status
        "statuses": {"CURRENT": "CURRENT", "SOURCE": "SOURCE", "HISTORICAL": "HISTORICAL", "SUPERSEDED": "SUPERSEDED"},
    },
}
TITLE_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")

# High-certainty patterns only: a false positive stops an agent that works unattended.
SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}")),
    ("Stripe key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("Google API key", re.compile(r"\bAIza[A-Za-z0-9_-]{35}")),
    ("AWS key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Google service account", re.compile(r'"private_key_id"\s*:\s*"[0-9a-f]{20,}"')),
]
RISKY_NAME = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]*)?|id_(?:rsa|ed25519|ecdsa)|[^/]*\.(?:pem|p8|p12|pfx|key|keystore|jks))$")
SAFE_NAME = re.compile(r"(?:^|/)\.env\.(?:example|sample|template)$|\.pub$")
ALLOW_MARK = "memory:allow"


# ---------------------------------------------------------------- basics

def git(root: Path, *args: str, check: bool = False) -> str:
    result = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=root,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and result.returncode:
        raise SystemExit(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout


def find_root() -> Path:
    top = git(Path.cwd(), "rev-parse", "--show-toplevel").strip()
    if not top:
        raise SystemExit("company-memory: run inside a git repository")
    return Path(top)


def load_config(root: Path) -> dict:
    path = root / CONFIG_REL
    config = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
    merged = {**DEFAULTS, **config}
    merged["retrieval"] = {**DEFAULTS["retrieval"], **config.get("retrieval", {})}
    merged["labels"] = {**DEFAULTS["labels"], **config.get("labels", {})}
    return merged


def status_re(config: dict) -> re.Pattern:
    label = re.escape(config["labels"]["status"])
    return re.compile(rf"^\*\*{label}:\*\*\s*`?([A-ZÁÉÍÓÚÑ]+)`?", re.MULTILINE)


def reviewed_re(config: dict) -> re.Pattern:
    label = re.escape(config["labels"]["reviewed"])
    return re.compile(rf"^\*\*{label}:\*\*\s*(\d{{4}}-\d{{2}}-\d{{2}})", re.MULTILINE)


def closed_states(config: dict) -> set[str]:
    return {s.upper() for s in config["labels"]["closed_states"]}


def normalize(text: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text).strip()


def tracked(root: Path) -> list[str]:
    """Files git knows about plus new files that are not ignored (agents check before committing)."""
    out = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({p for p in out.split("\0") if p})


def tracked_markdown(root: Path, config: dict) -> list[str]:
    skip = {config["instructions_file"], *config["instruction_links"], INDEX_REL}
    return [p for p in tracked(root) if p.endswith(".md") and p not in skip and (root / p).is_file()
            and not (root / p).is_symlink()]


def read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf8", errors="replace")
    except OSError:
        return ""


def doc_status(text: str, config: dict) -> str:
    """Canonical status (CURRENT, SOURCE, HISTORICAL, SUPERSEDED) or UNDECLARED."""
    match = status_re(config).search(text)
    return config["labels"]["statuses"].get(match.group(1), "UNDECLARED") if match else "UNDECLARED"


def status_label(canonical: str, config: dict) -> str:
    written = [w for w, c in config["labels"]["statuses"].items() if c == canonical]
    return written[0] if written else canonical


def last_commit_dates(root: Path) -> dict[str, str]:
    """Last commit date of every file, in one pass over the history."""
    dates, current = {}, ""
    for line in git(root, "log", "--format=@%cs", "--name-only").splitlines():
        if line.startswith("@"):
            current = line[1:]
        elif line.strip():
            dates.setdefault(line.strip(), current)
    return dates


def parse_table(text: str, stop_heading: str | None = None) -> list[list[str]]:
    """Rows of every Markdown table in `text`, header and separator excluded."""
    rows, in_table = [], False
    for line in text.splitlines():
        if stop_heading and line.strip().lower().startswith(stop_heading.lower()):
            break
        if not line.lstrip().startswith("|"):
            in_table = False
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not in_table:
            in_table = True  # header row
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows


def plain(cell: str) -> str:
    return re.sub(r"[`*]", "", cell).strip()


# ---------------------------------------------------------------- pending & decisions

def open_pending(root: Path, config: dict) -> list[dict]:
    text = read(root, config["pending_file"])
    items = []
    for cells in parse_table(text, stop_heading=config["labels"]["closed_heading"]):
        if len(cells) < 3:
            continue
        state = plain(cells[1]).split(" ")[0].upper()
        items.append({"id": plain(cells[0]), "state": state, "title": plain(cells[2])})
    return items


def recent_decisions(root: Path, config: dict, today: date) -> list[dict]:
    rows = []
    for cells in parse_table(read(root, config["decisions_file"])):
        if len(cells) < 4:
            continue
        try:
            day = date.fromisoformat(plain(cells[1]))
        except ValueError:
            continue
        if (today - day).days <= config["recent_decision_days"]:
            rows.append({"id": plain(cells[0]), "date": day, "state": plain(cells[2]), "text": plain(cells[3])})
    return sorted(rows, key=lambda r: (r["date"], r["id"]), reverse=True)


# ---------------------------------------------------------------- checks

def broken_links(root: Path, rel: str, text: str, files: set[str]) -> list[str]:
    errors = []
    base = (root / rel).parent
    for raw in LINK_RE.findall(text):
        link = unquote(raw.strip("<>").split("#", 1)[0])
        if not link or raw.startswith(("#", "/")) or re.match(r"^[a-z][a-z0-9+.-]*:", raw):
            continue
        target = Path(os.path.normpath(base / link))
        try:
            target_rel = target.relative_to(root).as_posix()
        except ValueError:
            errors.append(f"{rel}: link leaves the repo: {raw}")
            continue
        if not target.exists():
            errors.append(f"{rel}: broken link: {raw}")
        elif target.is_file() and target_rel not in files:
            errors.append(f"{rel}: link to a git-ignored file: {raw}")
    return errors


def instruction_problems(root: Path, config: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    main = root / config["instructions_file"]
    if not main.is_file():
        return [f"missing {config['instructions_file']}"], []
    for name in config["instruction_links"]:
        link = root / name
        if not link.exists() and not link.is_symlink():
            continue
        if not link.is_symlink():
            errors.append(f"{name} is a regular file, not a symlink to {config['instructions_file']}: "
                          f"edit {config['instructions_file']} only. If git wrote the link as text, run "
                          f"`git config core.symlinks true`, delete {name} and `git checkout -- {name}`.")
        elif os.readlink(link) != config["instructions_file"]:
            errors.append(f"{name} points to {os.readlink(link)}, expected {config['instructions_file']}")
    size, budget = main.stat().st_size, config["instruction_budget_bytes"]
    if size > budget:
        errors.append(f"{config['instructions_file']} is {size} bytes; agents truncate past {budget}. "
                      "Move detail to a canonical doc and link it.")
    elif size > 0.85 * budget:
        warnings.append(f"{config['instructions_file']} is at {size * 100 // budget}% of its {budget}-byte budget; "
                        "a new rule should displace an old one.")
    return errors, warnings


def reference_date(root: Path, rel: str, dates: dict[str, str], config: dict) -> str:
    candidates = [dates.get(rel, "")]
    reviewed = reviewed_re(config).search(read(root, rel))
    if reviewed:
        candidates.append(reviewed.group(1))
    return max((c for c in candidates if c), default="")


def evidence_date(root: Path, item) -> tuple[str, str]:
    """(label, last change date) of one evidence entry; empty date when it is not on this machine."""
    if isinstance(item, dict):
        repo = Path(os.path.expanduser(item["repo"]))
        path = item.get("path", ".")
        label = f"{item['repo']}:{path}"
        if not (repo / ".git").exists():
            return label, ""
        return label, git(repo, "log", "-1", "--format=%cs", "--", path).strip()
    return item, git(root, "log", "-1", "--format=%cs", "--", item).strip()


def freshness_warnings(root: Path, config: dict, today: date, dates: dict[str, str]) -> list[str]:
    warnings = []
    for auth in config["authorities"]:
        rel = auth["path"]
        if not (root / rel).is_file():
            continue
        ref = reference_date(root, rel, dates, config)
        if not ref:
            continue
        changed = []
        for item in auth.get("evidence", []):
            label, when = evidence_date(root, item)
            if when and when > ref:
                changed.append(f"{label} ({when})")
        if changed:
            warnings.append(f"{rel} ({auth['topic']}) was last reviewed {ref}, but its evidence changed since: "
                            f"{', '.join(changed)}. Re-check it, then update it or add **{config['labels']['reviewed']}:** {today}.")
        elif not auth.get("evidence"):
            age = (today - date.fromisoformat(ref)).days
            if age > config["stale_after_days"]:
                warnings.append(f"{rel} ({auth['topic']}) has no change or **{config['labels']['reviewed']}:** in {age} days.")
    return warnings


def pending_problems(root: Path, config: dict) -> list[str]:
    closed = [i["id"] for i in open_pending(root, config) if i["state"] in closed_states(config)]
    if closed:
        return [f"closed rows in the open table of {config['pending_file']} (move them to {config['labels']['closed_heading']}): "
                f"{', '.join(closed)}"]
    return []


def run_check(root: Path, today: date | None = None) -> tuple[list[str], list[str]]:
    today = today or date.today()
    config = load_config(root)
    files = set(tracked(root))
    errors, warnings = instruction_problems(root, config)
    topics = {}
    for auth in config["authorities"]:
        if auth["path"] not in files:
            errors.append(f"authority for '{auth['topic']}' points to a missing or git-ignored file: {auth['path']}")
        key = normalize(auth["topic"])
        if key in topics:
            errors.append(f"topic '{auth['topic']}' has two authorities: {topics[key]} and {auth['path']}")
        topics[key] = auth["path"]
    for route in config["task_routes"]:
        for source in route.get("sources", []):
            if source["path"] not in files:
                errors.append(f"task route '{route['id']}' reads a missing file: {source['path']}")
    for rel in tracked_markdown(root, config) + [config["instructions_file"]]:
        errors += broken_links(root, rel, read(root, rel), files)
    index = root / INDEX_REL
    if index.is_file() and index.read_text(encoding="utf8") != render_index(root, config):
        warnings.append(f"{INDEX_REL} is out of date: run `company-memory build`.")
    warnings += pending_problems(root, config)
    warnings += freshness_warnings(root, config, today, last_commit_dates(root))
    return errors, warnings


# ---------------------------------------------------------------- index

def render_index(root: Path, config: dict) -> str:
    docs = tracked_markdown(root, config)
    lines = ["# Index", "", "**Status:** `GENERATED` by `company-memory build` from `memory/config.json`. Do not edit.", "",
             "## Start here", "",
             "1. At session start: `python3 tools/company_memory.py start` (sync + what is current).",
             "2. Before a task: `python3 tools/company_memory.py context \"task\" --target path`.",
             "3. Looking for something: `python3 tools/company_memory.py find \"query\"`.",
             "4. Otherwise open only the authority for the topic below.", "",
             "## Authorities (one topic, one canonical document)", "", "| Topic | Canonical source |", "|---|---|"]
    for auth in config["authorities"]:
        lines.append(f"| {auth['topic']} | [`{auth['path']}`](../{auth['path']}) |")
    lines += ["", f"## Documents ({len(docs)})", "", "| Document | Status |", "|---|---|"]
    for rel in docs:
        lines.append(f"| [`{rel}`](../{rel}) | {status_label(doc_status(read(root, rel), config), config)} |")
    return "\n".join(lines) + "\n"


def run_build(root: Path) -> bool:
    content = render_index(root, load_config(root))
    path = root / INDEX_REL
    if path.is_file() and path.read_text(encoding="utf8") == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf8")
    return True


# ---------------------------------------------------------------- find & context

def query_terms(query: str, config: dict) -> list[str]:
    terms = [t for t in re.findall(r"\w+", normalize(query)) if len(t) > 2]
    aliases = {normalize(k): v for k, v in config["aliases"].items()}
    expanded = list(terms)
    for term in terms:
        for extra in aliases.get(term, []):
            expanded += [t for t in re.findall(r"\w+", normalize(extra)) if len(t) > 2]
    return list(dict.fromkeys(expanded))


def rank(root: Path, query: str, config: dict | None = None) -> list[tuple[int, str]]:
    """Deterministic lexical ranking. Returns [] when nothing matches (abstains)."""
    config = config or load_config(root)
    terms = query_terms(query, config)
    keywords: dict[str, list[str]] = {}
    for auth in config["authorities"]:
        keywords.setdefault(auth["path"], []).extend(normalize(k) for k in auth.get("keywords", [auth["topic"]]))
    ranked = []
    for rel in tracked_markdown(root, config):
        text = read(root, rel)
        title = TITLE_RE.search(text)
        ntitle, npath, ntext = normalize(title.group(1) if title else ""), normalize(rel), normalize(text)
        score = 0
        for term in terms:
            score += 12 * ntitle.count(term) + 5 * npath.count(term) + min(8, ntext.count(term))
            score += 20 * sum(term in kw for kw in keywords.get(rel, []))
        if not score:
            continue
        score += 8 if rel in keywords else 0
        if doc_status(text, config) in {"HISTORICAL", "SUPERSEDED"}:
            score = max(1, score // 3)
        ranked.append((score, rel))
    return sorted(ranked, key=lambda x: (-x[0], x[1]))


def select_route(query: str, target: str | None, config: dict) -> dict | None:
    words = set(re.findall(r"\w+", normalize(query)))
    best, best_score = None, 0
    for route in config["task_routes"]:
        score = sum(normalize(t) in words for t in route.get("terms", []))
        if target and any(target.startswith(p) for p in route.get("path_prefixes", [])):
            score += 10
        if score > best_score:
            best, best_score = route, score
    return best


def render_context(root: Path, task: str, target: str | None) -> str:
    config = load_config(root)
    route = select_route(task, target, config)
    lines = [f"# Context for: {task}", ""]
    seen = set()
    if route:
        lines += [f"Route `{route['id']}`. Read in this order before acting:", ""]
        for source in route.get("sources", []):
            seen.add(source["path"])
            lines.append(f"- `{source['path']}` ({source.get('role', 'source')})")
    others = [rel for _, rel in rank(root, task, config) if rel not in seen][:3]
    if others:
        header = "Related documents (open only if needed):" if route else "Most relevant documents:"
        lines += ([""] if route else []) + [header, ""] + [f"- `{rel}`" for rel in others]
    if len(lines) == 2:
        lines.append("No route or document matches. Check memory/INDEX.md, or add a task route to memory/config.json.")
    if target:
        lines += ["", f"Target: `{target}` " + ("(exists: edit, do not recreate)" if (root / target).exists()
                                                 else "(new file)")]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- status & start

def render_status(root: Path, today: date | None = None) -> str:
    today = today or date.today()
    config = load_config(root)
    dates = last_commit_dates(root)
    items = [i for i in open_pending(root, config) if i["state"] not in closed_states(config)]
    lines = [f"# Current as of {today}", "", "Open the source before acting.", "",
             f"## Open work ({len(items)}): `{config['pending_file']}`", ""]
    lines += [f"- {i['id']} `{i['state']}`: {i['title'][:110]}" for i in items] or ["- None."]
    decisions = recent_decisions(root, config, today)
    lines += ["", f"## Decisions in the last {config['recent_decision_days']} days ({len(decisions)}), newest first", ""]
    lines += [f"- {d['id']} ({d['date']}, {d['state']}): {d['text'][:160]}" for d in decisions] or ["- None."]
    recent = sorted(((day, rel) for rel, day in dates.items() if rel.endswith(".md") and rel != INDEX_REL
                     and (root / rel).is_file()
                     and (today - date.fromisoformat(day)).days <= config["recent_doc_days"]), reverse=True)[:12]
    lines += ["", f"## Documents touched in the last {config['recent_doc_days']} days", ""]
    lines += [f"- {day} `{rel}`" for day, rel in recent] or ["- None."]
    errors, warnings = instruction_problems(root, config)
    warnings = errors + warnings + pending_problems(root, config) + freshness_warnings(root, config, today, dates)
    lines += ["", "## Maintenance", ""] + ([f"- {w}" for w in warnings] or ["- None."])
    text = "\n".join(lines) + "\n"
    limit = config["status_max_chars"]
    return text if len(text) <= limit else text[:limit].rsplit("\n", 1)[0] + "\n… (truncated; open the source)\n"


def run_start(root: Path) -> str:
    """Sync without overwriting anyone's work, enable the hooks, then show what is current."""
    out = ["## Git sync", git(root, "status", "-sb").splitlines()[0] if git(root, "status", "-sb") else ""]
    try:
        fetched = subprocess.run(["git", "fetch", "--all", "--prune", "-q"], cwd=root, capture_output=True,
                                 timeout=20).returncode == 0
    except subprocess.TimeoutExpired:
        fetched = False
    if not fetched:
        out.append("WARNING: git fetch failed (offline?); remote changes may be missing.")
    elif git(root, "rev-parse", "-q", "--verify", "@{u}").strip():
        behind = int(git(root, "rev-list", "--count", "HEAD..@{u}").strip() or 0)
        ahead = int(git(root, "rev-list", "--count", "@{u}..HEAD").strip() or 0)
        dirty = bool(git(root, "status", "--porcelain").strip())
        if behind and not ahead and not dirty:
            ok = subprocess.run(["git", "pull", "--ff-only", "-q"], cwd=root).returncode == 0
            out.append(f"Fast-forwarded {behind} remote commits." if ok else "WARNING: fast-forward failed.")
        elif behind:
            out.append(f"WARNING: {behind} remote commits not merged and there are local changes or divergence "
                       f"({ahead} local). Do not edit until this is resolved without overwriting anything.")
        else:
            out.append("Up to date with the remote.")
    hooks = git(root, "config", "--get", "core.hooksPath").strip()
    if not hooks and (root / ".githooks").is_dir():
        git(root, "config", "core.hooksPath", ".githooks")
        out.append("Pre-commit scan enabled on this machine (.githooks).")
    elif hooks and hooks != ".githooks":
        out.append(f"WARNING: core.hooksPath is {hooks}; the company-memory pre-commit scan does not run here.")
    return "\n".join(out) + "\n\n" + render_status(root)


# ---------------------------------------------------------------- scan

def exclusion_terms(root: Path) -> list[str]:
    """Private terms that must never be committed, from an untracked local file (one per line)."""
    path = root / EXCLUSIONS_LOCAL
    if not path.is_file():
        return []
    terms = [line.strip() for line in path.read_text(encoding="utf8").splitlines()]
    return [t for t in terms if t and not t.startswith("#") and len(t) >= 3]


def scan_line(line: str, terms: list[str] = ()) -> list[str]:
    if ALLOW_MARK in line:
        return []
    found = [name for name, pattern in SECRET_PATTERNS if pattern.search(line)]
    low = normalize(line)
    found += ["private term (.memory-exclusions)" for t in terms if normalize(t) in low][:1]
    return found


def risky_name(path: str) -> bool:
    return bool(RISKY_NAME.search(path)) and not SAFE_NAME.search(path)


def scan(root: Path, staged: bool) -> list[tuple[str, int, str]]:
    terms = exclusion_terms(root)
    config = load_config(root)
    findings = []
    if staged:
        names = [n for n in git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z").split("\0") if n]
        findings += [(n, 0, "credential file") for n in names if risky_name(n)]
        for name in config["instruction_links"]:
            mode = git(root, "ls-files", "-s", "--", name).split(" ")[0]
            if mode and mode != "120000" and name in names:
                findings.append((name, 0, f"must stay a symlink to {config['instructions_file']}"))
        path, lineno = None, 0
        for raw in git(root, "diff", "--cached", "-U0", "--no-color", "--diff-filter=ACMRT").splitlines():
            if raw.startswith("+++ "):
                path = raw[6:] if raw.startswith("+++ b/") else None
            elif raw.startswith("@@"):
                match = re.search(r"\+(\d+)", raw)
                lineno = int(match.group(1)) if match else 0
            elif raw.startswith("+") and path:
                findings += [(path, lineno, kind) for kind in scan_line(raw[1:], terms)]
                lineno += 1
        return findings
    for name in tracked(root):
        if risky_name(name):
            findings.append((name, 0, "credential file"))
        for number, line in enumerate(read(root, name).splitlines(), 1):
            findings += [(name, number, kind) for kind in scan_line(line, terms)]
    return findings


# ---------------------------------------------------------------- eval

def run_eval(root: Path) -> tuple[dict, list[str]]:
    """recall@3 and MRR on answerable cases; abstention on cases whose expected answer is null."""
    config = load_config(root)
    path = root / config["retrieval"]["cases"]
    cases = json.loads(path.read_text(encoding="utf8")) if path.is_file() else []
    hits, rr, answerable, abstained, unanswerable, misses = 0, 0.0, 0, 0, 0, []
    for case in cases:
        results = [rel for _, rel in rank(root, case["query"], config)]
        if case.get("expect") is None:
            unanswerable += 1
            abstained += not results
            if results:
                misses.append(f"should abstain: {case['query']!r} -> {results[0]}")
            continue
        answerable += 1
        position = results.index(case["expect"]) + 1 if case["expect"] in results else 0
        hits += 0 < position <= 3
        rr += 1 / position if position else 0
        if not 0 < position <= 3:
            misses.append(f"miss: {case['query']!r} expected {case['expect']}, got {results[:3]}")
    metrics = {"cases": len(cases),
               "recall_at_3": hits / answerable if answerable else 1.0,
               "mrr": rr / answerable if answerable else 1.0,
               "abstention": abstained / unanswerable if unanswerable else 1.0}
    return metrics, misses


# ---------------------------------------------------------------- init

def run_init(target: Path) -> list[str]:
    source = Path(__file__).resolve().parent
    template = source / "template"
    if not template.is_dir():
        raise SystemExit("company-memory init must run from a company-memory checkout (template/ not found)")
    target.mkdir(parents=True, exist_ok=True)
    if not (target / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=target, check=True)
    report = []

    def place(rel: str, src: Path):
        dest = target / rel
        if dest.exists() or dest.is_symlink():
            report.append(f"kept   {rel} (already exists)")
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        report.append(f"create {rel}")

    for src in sorted(p for p in template.rglob("*") if p.is_file()):
        place(src.relative_to(template).as_posix(), src)
    place("tools/company_memory.py", source / "company_memory.py")
    place(".claude/skills/company-memory/SKILL.md", source / "skills/company-memory/SKILL.md")
    for name in DEFAULTS["instruction_links"]:
        link = target / name
        if link.exists() or link.is_symlink():
            report.append(f"kept   {name} (already exists: merge it into AGENTS.md, then replace it with a symlink)")
        else:
            link.symlink_to(DEFAULTS["instructions_file"])
            report.append(f"link   {name} -> {DEFAULTS['instructions_file']}")
    hook = target / ".githooks/pre-commit"
    if hook.is_file():
        hook.chmod(0o755)
    gitignore = target / ".gitignore"
    existing = gitignore.read_text(encoding="utf8") if gitignore.is_file() else ""
    wanted = ["/.env*", "!/.env.example", f"/{EXCLUSIONS_LOCAL}"]
    missing = [line for line in wanted if line not in existing.splitlines()]
    if missing:
        with gitignore.open("a", encoding="utf8") as handle:
            handle.write(("\n" if existing and not existing.endswith("\n") else "")
                         + "# company-memory: local keys and private terms never enter git\n" + "\n".join(missing) + "\n")
        report.append("update .gitignore")
    git(target, "config", "core.hooksPath", ".githooks")
    run_build(target)
    report.append(f"build  {INDEX_REL}")
    return report


# ---------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="company-memory", description="Git-native shared memory for coding agents.")
    parser.add_argument("--version", action="version", version=f"company-memory {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("start", help="safe git sync + what is current")
    sub.add_parser("status", help="open work, recent decisions, touched docs, warnings")
    p = sub.add_parser("find", help="rank documents for a query")
    p.add_argument("query")
    p.add_argument("-n", type=int, default=8)
    p = sub.add_parser("context", help="what to read before a task")
    p.add_argument("task")
    p.add_argument("--target")
    sub.add_parser("build", help="regenerate memory/INDEX.md")
    sub.add_parser("check", help="validate the brain")
    p = sub.add_parser("scan", help="block keys, credential files and private terms")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true")
    group.add_argument("--all", action="store_true")
    sub.add_parser("eval", help="measure find against memory/retrieval_cases.json")
    p = sub.add_parser("init", help="scaffold a new brain")
    p.add_argument("dir")
    args = parser.parse_args(argv)

    if args.command == "init":
        print("\n".join(run_init(Path(args.dir).resolve())))
        print("\nNext: fill AGENTS.md and memory/config.json, then `python3 tools/company_memory.py check`.")
        return 0
    root = find_root()
    if args.command == "start":
        print(run_start(root), end="")
    elif args.command == "status":
        print(render_status(root), end="")
    elif args.command == "find":
        results = rank(root, args.query)[: args.n]
        print("\n".join(f"{score:4d}  {rel}" for score, rel in results) or "No match.")
    elif args.command == "context":
        print(render_context(root, args.task, args.target), end="")
    elif args.command == "build":
        print(f"{INDEX_REL} " + ("updated" if run_build(root) else "unchanged"))
    elif args.command == "check":
        errors, warnings = run_check(root)
        for line in errors:
            print(f"ERROR   {line}")
        for line in warnings:
            print(f"WARNING {line}")
        print("OK" if not errors else f"{len(errors)} error(s)")
        return 1 if errors else 0
    elif args.command == "scan":
        findings = scan(root, args.staged)
        if not findings:
            return 0
        print("Blocked: possible key, credential file or private term (values are never shown).", file=sys.stderr)
        for path, line, kind in findings:
            print(f"  {path}:{line}  {kind}" if line else f"  {path}  {kind}", file=sys.stderr)
        print(f"Fix: remove it (keys go in an ignored .env file), `git restore --staged <file>`, commit again. "
              f"True false positive: add «{ALLOW_MARK}» to that line. Never use --no-verify.", file=sys.stderr)
        return 1
    elif args.command == "eval":
        metrics, misses = run_eval(root)
        print(json.dumps(metrics, indent=2))
        for miss in misses:
            print(miss)
        floor = load_config(root)["retrieval"]
        failed = metrics["recall_at_3"] < floor["min_recall_at_3"] or metrics["abstention"] < floor["min_abstention"]
        return 1 if failed else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
