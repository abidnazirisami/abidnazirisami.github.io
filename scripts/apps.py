#!/usr/bin/env python3
"""
The list of applications shared by the bug scripts.

bugs/apps.json has two keys. "domains" is the order of the groups on the
homepage. "apps" holds one entry per application, in the order the
spreadsheet lists them:

    slug      id used in page anchors and _data/bug_stats.json
    name      name shown on the site
    sheet     tab name in the spreadsheet (no "/" allowed)
    file      the application's CSV under bugs/
    category  pill shown next to the name on the bugs page
    domain    homepage group, one of "domains"
    repos     GitHub "owner/repo" names, used by sync_github_issues.py

An entry whose CSV does not exist yet has no reports and is skipped.

sync_github_issues.py appends an entry when it meets a repository that no
entry lists. Edit the entry afterwards to give it a proper name and domain.
"""

import json
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
BUGS_DIR = REPO_ROOT / "bugs"
APPS_FILE = BUGS_DIR / "apps.json"


def load_registry() -> Dict:
    return json.loads(APPS_FILE.read_text(encoding="utf-8"))


def load_apps() -> List[Dict]:
    """The applications that have a CSV. An entry without one has no reports yet."""
    return [app for app in load_registry()["apps"] if (BUGS_DIR / app["file"]).exists()]


def save_registry(registry: Dict) -> None:
    apps = ",\n".join("    " + json.dumps(app, ensure_ascii=False) for app in registry["apps"])
    APPS_FILE.write_text(
        "{\n"
        f'  "domains": {json.dumps(registry["domains"], ensure_ascii=False)},\n'
        '  "apps": [\n' + apps + "\n  ]\n}\n",
        encoding="utf-8",
    )


def domains() -> List[Tuple[str, List[str]]]:
    """[(domain name, [slugs])] in the order of "domains"; unlisted domains come last.

    Only applications with a CSV count, so a domain without reports is left out.
    """
    grouped: Dict[str, List[str]] = {name: [] for name in load_registry()["domains"]}
    for app in load_apps():
        grouped.setdefault(app["domain"], []).append(app["slug"])
    return [(name, slugs) for name, slugs in grouped.items() if slugs]


def repo_index(apps: List[Dict]) -> Dict[str, Dict]:
    """{lowercased "owner/repo": app entry}."""
    return {repo.lower(): app for app in apps for repo in app.get("repos", [])}
