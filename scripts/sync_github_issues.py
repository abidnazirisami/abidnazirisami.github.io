#!/usr/bin/env python3
"""
Add the GitHub issues reported by an account to the bugs page.

The script lists every issue the account opened on GitHub, skips the ones whose
link already appears in a CSV under bugs/, and appends the rest to the CSV of
their application. A repository that no entry of bugs/apps.json lists gets a
new entry. Then it regenerates the bugs page and the homepage counts.

Each new row is filled in as follows:

    status     open -> Pending, or Confirmed when a maintainer label such as
               "triaged", "accepted" or "confirmed" is set;
               closed as completed by someone else -> Fixed;
               closed as not planned or as duplicate -> Rejected.
               An issue the account closed itself (a double post or a
               withdrawn report) is not added; the script lists it instead.
    tool       the project named in the issue (Agentic-PBT, Centaur, FlashFuzz,
               Greyfox or RBFuzzer); "Ongoing Project" when none is named
    bug_type   Crash when the title mentions a crash, otherwise Functional
    api(s)     the `code` span or dotted name the title starts with, if any
    note       the title, or the reason a rejected issue was closed

Statuses of issues already on the page are not touched; record changes to them
in bugs/status_updates.csv as before.

Usage:
    python3 scripts/sync_github_issues.py              # add new issues, regenerate
    python3 scripts/sync_github_issues.py --dry-run    # only list what would change
    python3 scripts/sync_github_issues.py --no-regenerate

A token is optional. The script uses the first GITHUB_TOKEN that GitHub accepts,
from --token, .env or the environment, in that order, and without one it uses GitHub's anonymous search limit (10 requests a
minute), which is enough for up to 1,000 issues.
"""

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))
from apps import BUGS_DIR, REPO_ROOT, load_registry, repo_index, save_registry  # noqa: E402
from bug_titles import TITLES_FILE, normalize_url  # noqa: E402
from split_rq3_bugs import ONGOING_PROJECT  # noqa: E402

DEFAULT_USER = "jiren-the-gray"
CLOSED_BY_CACHE = REPO_ROOT / "bugs_data" / "closed_by.json"
FIELDS = ["api(s)", "link", "Status", "data_dependent", "comments", "bug_type", "pr", "pr_link", "note", "tool"]
URL_RE = re.compile(r"https?://[^\s,\);\"]+")

# Project names as they appear in an issue, and the label the CSVs use.
PROJECT_PATTERNS = [
    (re.compile(r"\bagentic[- ]pbt\b", re.I), "Agentic-PBT"),
    (re.compile(r"\bcentaur\b", re.I), "Centaur"),
    (re.compile(r"\bflash-?fuzz\b", re.I), "Flashfuzz"),
    (re.compile(r"\bgreyfox\b", re.I), "Greyfox"),
    (re.compile(r"\brbfuzzer\b", re.I), "RBF"),
]

# Labels by which maintainers accept a report. "needs triage" and "triage
# review" do not match, because they mean the opposite.
CONFIRMING_LABEL_RE = re.compile(r"^(?:status[:/ ]\s*)?(triaged|accepted|confirmed|bug confirmed)$", re.I)
CRASH_RE = re.compile(
    r"crash|segfault|segmentation fault|sigsegv|sigabrt|sigfpe|\babort|\bpanic|"
    r"internal compiler error|\bICE\b|stack overflow|overflows the stack",
    re.I,
)
# The API is taken only from the start of the title: a leading `code` span or
# a leading dotted name such as torch.fmod. A code span later in the title is
# usually a value, not the API.
LEADING_CODE_RE = re.compile(r"^\s*`([^`]+)`")
DOTTED_NAME_RE = re.compile(r"^\s*([A-Za-z_]\w*(?:\.\w+)+)")


# --------------------------------------------------------------------------
# GitHub
# --------------------------------------------------------------------------

def token_candidates(cli_token: Optional[str]) -> List[str]:
    """Tokens to try, in order: --token, .env, then the environment."""
    found = [cli_token] if cli_token else []
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.strip().removeprefix("export ").partition("=")
            if key.strip() == "GITHUB_TOKEN" and value.strip():
                found.append(value.strip().strip("'\""))
    if os.environ.get("GITHUB_TOKEN"):
        found.append(os.environ["GITHUB_TOKEN"])
    return list(dict.fromkeys(found))


def pick_token(cli_token: Optional[str]) -> Optional[str]:
    """The first token GitHub accepts, or None to go on without one.

    Each candidate is tried, so an expired token in the shell environment does
    not hide a working one in .env.
    """
    for i, token in enumerate(token_candidates(cli_token), 1):
        try:
            github_get("https://api.github.com/rate_limit", token)
            return token
        except urllib.error.HTTPError as err:
            if err.code != 401:
                raise
            print(f"GitHub rejected token {i} of {len(token_candidates(cli_token))} (401).")
    print("No working token; going on without one (60 requests an hour).")
    return None


def github_get(url: str, token: Optional[str]) -> Dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "bug-list-sync"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as err:
            # The search API answers 403 or 429 when the rate limit is spent.
            # Wait for the reset, up to an hour, rather than fail halfway.
            if err.code in (403, 429) and attempt < 2:
                reset = int(err.headers.get("X-RateLimit-Reset", "0") or 0)
                wait = max(5, reset - int(time.time()) + 2) if reset else 60
                if wait > 3700:
                    raise
                print(f"Rate limited by GitHub; waiting {wait // 60} min {wait % 60} s for the limit to reset.", flush=True)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError("unreachable")


def add_closed_by(issues: List[Dict], token: Optional[str]) -> None:
    """Set issue["closed_by"] to the login that closed each closed issue.

    The search API leaves this field out, so each closed issue costs one request
    (GitHub allows 60 an hour without a token). Answers are cached in
    bugs_data/closed_by.json, keyed by link and closing time, so a rerun asks
    again only for issues closed since.
    """
    cache = json.loads(CLOSED_BY_CACHE.read_text(encoding="utf-8")) if CLOSED_BY_CACHE.exists() else {}
    todo = [i for i in issues if i["state"] == "closed"]
    try:
        for issue in todo:
            key = f"{issue['html_url']}@{issue.get('closed_at')}"
            if key not in cache:
                try:
                    full = github_get(issue["url"], token)
                except urllib.error.HTTPError as err:
                    sys.exit(f"Could not read {issue['html_url']} ({err.code}). "
                             "GitHub allows 60 requests an hour without a token; set GITHUB_TOKEN to raise the limit.")
                cache[key] = (full.get("closed_by") or {}).get("login", "")
            issue["closed_by"] = cache[key]
    finally:
        CLOSED_BY_CACHE.parent.mkdir(exist_ok=True)
        CLOSED_BY_CACHE.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def fetch_issues(user: str, token: Optional[str]):
    """Every issue (not pull request) that `user` opened, oldest first, and the
    token to use from now on (None if GitHub rejected it)."""
    query = urllib.parse.quote(f"author:{user} is:issue")
    items: List[Dict] = []
    page = 1
    while True:
        url = f"https://api.github.com/search/issues?q={query}&sort=created&order=asc&per_page=100&page={page}"
        try:
            data = github_get(url, token)
        except urllib.error.HTTPError as err:
            if err.code == 401 and token:
                print("GitHub rejected the token (401); continuing without it.")
                token = None
                continue
            raise
        items.extend(data["items"])
        total = data["total_count"]
        if not data["items"] or len(items) >= min(total, 1000):
            break
        page += 1
    if total > 1000:
        print(f"Warning: GitHub search returns at most 1,000 of the {total} issues; the rest were not checked.")
    if data.get("incomplete_results"):
        print("Warning: GitHub marked the search results as incomplete; run the script again later.")
    # Issues in the account's own repositories are not bug reports to others.
    return [i for i in items if repo_name(i).split("/")[0].lower() != user.lower()], token


def repo_name(issue: Dict) -> str:
    return issue["repository_url"].split("/repos/", 1)[1]


# --------------------------------------------------------------------------
# What the site already lists
# --------------------------------------------------------------------------

def tracked_links() -> Set[str]:
    """Every link in every CSV under bugs/, so a report listed anywhere counts."""
    links: Set[str] = set()
    for path in BUGS_DIR.glob("*.csv"):
        for url in URL_RE.findall(path.read_text(encoding="utf-8")):
            links.add(normalize_url(url))
    return links


# --------------------------------------------------------------------------
# One CSV row per issue
# --------------------------------------------------------------------------

def project_of(issue: Dict) -> str:
    text = " ".join([issue.get("title") or "", issue.get("body") or ""] + [l["name"] for l in issue.get("labels", [])])
    found = {label for pattern, label in PROJECT_PATTERNS if pattern.search(text)}
    # Two projects named in one issue is as unclear as none.
    return found.pop() if len(found) == 1 else ONGOING_PROJECT


def status_of(issue: Dict) -> str:
    if issue["state"] == "closed":
        reason = issue.get("state_reason") or "completed"
        return "Fixed" if reason == "completed" else "Rejected"
    if any(CONFIRMING_LABEL_RE.match(l["name"].strip()) for l in issue.get("labels", [])):
        return "Confirmed"
    return "Pending"


def api_of(title: str) -> str:
    m = LEADING_CODE_RE.match(title) or DOTTED_NAME_RE.match(title)
    if not m:
        return ""
    # Drop arguments: `cumulative_eval(..., min_samples=0)` -> cumulative_eval.
    return m.group(1).split("(")[0].strip()


def make_row(issue: Dict) -> Dict[str, str]:
    title = (issue.get("title") or "").strip()
    status = status_of(issue)
    note = title
    if status == "Rejected":
        reason = issue.get("state_reason")
        note = "Closed as duplicate" if reason == "duplicate" else "Closed as not planned"
    return {
        "api(s)": api_of(title),
        "link": issue["html_url"],
        "Status": status,
        "data_dependent": "",
        "comments": "",
        "bug_type": "Crash" if CRASH_RE.search(title) else "Functional",
        "pr": "",
        "pr_link": "",
        "note": note,
        "tool": project_of(issue),
    }


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def new_app_entry(repo: str, registry: Dict) -> Dict:
    """A placeholder entry for a repository that bugs/apps.json does not list."""
    name = repo.split("/")[1]
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "app"
    taken = {a["slug"] for a in registry["apps"]}
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}_{n}", n + 1
    entry = {
        "slug": slug,
        "name": name,
        "sheet": re.sub(r"[\[\]:*?/\\]", "_", name)[:31],
        "file": f"{slug}.csv",
        "category": "Open-Source Software",
        "domain": "Other systems",
        "repos": [repo],
    }
    registry["apps"].append(entry)
    if "Other systems" not in registry["domains"]:
        registry["domains"].append("Other systems")
    return entry


def summary_line(rows: List[Dict[str, str]]) -> str:
    """The "Reported:" first line, counted as split_rq3_bugs.py counts it."""
    confirmed = sum(1 for r in rows if r.get("Status") in ["Confirmed", "Fixed", "Previously Fixed", "Previously Reported"])
    fixed = sum(1 for r in rows if r.get("Status") in ["Fixed", "Previously Fixed"] or r.get("pr") == "Yes")
    rejected = sum(1 for r in rows if r.get("Status") == "Rejected")
    return f"Reported:,{len(rows)},{confirmed},{fixed},,,{rejected},,,"


def append_rows(csv_path: Path, new_rows: List[Dict[str, str]]) -> None:
    """Append rows to an application CSV and refresh its first line.

    Existing rows are copied as they are, so the diff shows only the new ones.
    """
    out = io.StringIO()
    csv.DictWriter(out, fieldnames=FIELDS, lineterminator="\n").writerows(new_rows)

    if csv_path.exists():
        lines = csv_path.read_text(encoding="utf-8").splitlines()
        old_rows = list(csv.DictReader(lines[2:]))
        body = lines[1:]
    else:
        old_rows = []
        body = [",,,,,,,,,", ",".join(FIELDS)]

    text = "\n".join([summary_line(old_rows + new_rows)] + body) + "\n" + out.getvalue()
    csv_path.write_text(text, encoding="utf-8")


def add_titles(issues: List[Dict]) -> None:
    stored = json.loads(TITLES_FILE.read_text(encoding="utf-8")) if TITLES_FILE.exists() else {}
    for issue in issues:
        stored[normalize_url(issue["html_url"])] = issue["title"].strip()
    TITLES_FILE.write_text(json.dumps(stored, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user", default=DEFAULT_USER, help=f"GitHub account (default: {DEFAULT_USER})")
    parser.add_argument("--token", help="GitHub token (default: GITHUB_TOKEN from .env, then from the environment)")
    parser.add_argument("--dry-run", action="store_true", help="list the new issues without writing anything")
    parser.add_argument("--no-regenerate", action="store_true", help="update the CSVs but not the page")
    args = parser.parse_args()

    issues, token = fetch_issues(args.user, pick_token(args.token))
    known = tracked_links()
    new = [i for i in issues if normalize_url(i["html_url"]) not in known]
    print(f"{args.user} opened {len(issues)} issues on GitHub; {len(issues) - len(new)} are on the site, {len(new)} are new.")

    add_closed_by(new, token)
    self_closed = [i for i in new if i["state"] == "closed" and i["closed_by"].lower() == args.user.lower()]
    new = [i for i in new if i not in self_closed]
    if self_closed:
        print(f"\nNot added, because {args.user} closed them (add them by hand if they belong on the page):")
        for i in self_closed:
            print(f"  {i['html_url']}  {i['title'][:70]}")
    if not new:
        return

    registry = load_registry()
    by_repo = repo_index(registry["apps"])
    grouped: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    apps_by_slug: Dict[str, Dict] = {}
    added_apps: List[Dict] = []

    for issue in new:
        repo = repo_name(issue)
        app = by_repo.get(repo.lower())
        if app is None:
            app = new_app_entry(repo, registry)
            by_repo[repo.lower()] = app
            added_apps.append(app)
        apps_by_slug[app["slug"]] = app
        grouped[app["slug"]].append(make_row(issue))

    for slug, rows in grouped.items():
        app = apps_by_slug[slug]
        exists = (BUGS_DIR / app["file"]).exists()
        print(f"\n{app['name']} (bugs/{app['file']}{'' if exists else ', new file'}): {len(rows)} new")
        for r in rows:
            print(f"  {r['Status']:<9} {r['tool']:<15} {r['link']}")

    if added_apps:
        print("\nRepositories not in bugs/apps.json; added with placeholder name and domain:")
        for app in added_apps:
            print(f"  {app['repos'][0]} -> {app['slug']}")

    if args.dry_run:
        print("\nDry run: nothing written.")
        return

    for slug, rows in grouped.items():
        append_rows(BUGS_DIR / apps_by_slug[slug]["file"], rows)
    if added_apps:
        save_registry(registry)
    add_titles(new)
    print(f"\nAdded {len(new)} issues to {len(grouped)} CSVs and their titles to {TITLES_FILE.relative_to(REPO_ROOT)}.")
    if added_apps:
        print("Give the new entries in bugs/apps.json a proper name, category and domain, then regenerate.")

    if not args.no_regenerate:
        print()
        subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "generate_bugs_page.py")], check=True)


if __name__ == "__main__":
    main()
