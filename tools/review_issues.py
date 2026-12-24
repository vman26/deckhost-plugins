#!/usr/bin/env python3
"""Keeps one open "review-update" issue per plugin that waits for a maintainer.

    python3 tools/review_issues.py update-report.json failed.txt

update-report.json comes from `catalog.py update`, failed.txt from check-packages.sh. A plugin that
needs a review gets an issue, or its open one is rewritten when the release changed; extra open issues
of the same plugin and issues of plugins that need no review any more are closed. A plugin whose release
couldn't be read this time keeps its issue. Uses the gh command line (GH_TOKEN).
"""

import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
LABEL = "review-update"
TITLE = re.compile(r"^Review update: (\S+)")
FAILED_CHECKS = "the package failed the checks (see the workflow run)"


def waiting(report: dict, failed: list[str], repository_of) -> list[dict]:
    """What needs a review: the report's own list and the updates whose package failed the checks."""
    items = list(report["review"])
    updated = {item["id"]: item for item in report["updated"]}
    for file in failed:
        plugin_id = pathlib.Path(file).stem
        version = updated.get(plugin_id, {}).get("version", "?")
        items.append({"id": plugin_id, "version": version, "repository": repository_of(plugin_id), "reasons": [FAILED_CHECKS]})
    return items


def title_of(item: dict) -> str:
    return f"Review update: {item['id']} {item['version']}"


def body_of(item: dict) -> str:
    return (f"The newest release of {item['repository']} wasn't listed automatically:\n\n"
            + "".join(f"- {reason}\n" for reason in item["reasons"])
            + f"\nIf it's fine, run **Actions → update → Run workflow** with `{item['id']}` under *approve*. "
            + "If it isn't, set `\"auto_update\": false` in its entry (a pull request) or remove it.")


def plan(items: list[dict], issues: list[dict], unread: set[str]) -> list[tuple]:
    """The steps that bring the open issues in line: ("create", item), ("edit", number, item) and
    ("close", number, reason). The newest open issue of a plugin is the one that stays."""
    open_issues = {}
    for issue in sorted(issues, key=lambda issue: issue["number"], reverse=True):
        if match := TITLE.match(issue["title"]):
            open_issues.setdefault(match.group(1), []).append(issue)

    steps = []
    for item in items:
        kept, *extra = open_issues.pop(item["id"], []) or [None]
        if kept is None:
            steps.append(("create", item))
            continue
        if kept["title"] != title_of(item) or kept["body"].replace("\r\n", "\n").strip() != body_of(item).strip():
            steps.append(("edit", kept["number"], item))
        steps += [("close", issue["number"], f"#{kept['number']} is about the newest release.") for issue in extra]
    for plugin_id, left in open_issues.items():
        if plugin_id not in unread:
            steps += [("close", issue["number"], "This plugin has no update waiting for a review any more.") for issue in left]
    return steps


def gh(*arguments: str) -> str:
    return subprocess.run(["gh", *arguments], capture_output=True, text=True, check=True).stdout


def run(step: tuple) -> None:
    action, *rest = step
    if action == "create":
        gh("issue", "create", "--title", title_of(rest[0]), "--label", LABEL, "--body", body_of(rest[0]))
    elif action == "edit":
        gh("issue", "edit", str(rest[0]), "--title", title_of(rest[1]), "--body", body_of(rest[1]))
    else:
        gh("issue", "close", str(rest[0]), "--comment", rest[1])


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__)
        return 2
    report = json.loads(pathlib.Path(arguments[0]).read_text(encoding="utf-8"))
    failed = [line.strip() for line in pathlib.Path(arguments[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    items = waiting(report, failed, lambda plugin_id: json.loads((ROOT / "plugins" / f"{plugin_id}.json").read_text(encoding="utf-8")).get("repository", ""))
    issues = json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--limit", "500", "--json", "number,title,body"))
    for step in plan(items, issues, set(report["unread"])):
        print(step)
        run(step)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
