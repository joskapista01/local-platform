"""Makes a pull request that changes tests or CI easy to spot, and fails until its description says why.

It only talks to the GitHub API. It never checks out or runs code from the pull request, so it is safe to run with
`pull_request_target`, where the pull request cannot change this check.
"""
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys

COVERED = [
    ".github/*",
    "tests/*", "*/tests/*",
    "test_*.py", "*/test_*.py",
    "conftest.py", "*/conftest.py",
    "pytest.ini", "*/pytest.ini",
]
SECTION = "Test and CI changes"
LABEL = "⚠ touches-tests"
MARKER = "<!-- flag-test-changes -->"
BOT = "github-actions[bot]"
DEPENDABOT = "dependabot[bot]"
SHOWN = 100  # a comment holds at most 65,536 characters


def api(path, method="GET", **fields):
    pages = ["--paginate", "--slurp"] if method == "GET" and "per_page" in path else []
    body = ["--input", "-"] if fields else []
    result = subprocess.run(["gh", "api", "-X", method, path, *pages, *body],
                            input=json.dumps(fields) if fields else None, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{method} {path}: {result.stderr.strip()}")
    data = json.loads(result.stdout) if result.stdout.strip() else None
    return [item for page in data for item in page] if pages else data


def covered(files, patterns):
    """A file moved out of a covered folder counts too, so the old name is checked as well."""
    return [f for f in files
            if any(fnmatch.fnmatchcase(name, pattern)
                   for name in (f["filename"], f.get("previous_filename") or f["filename"]) for pattern in patterns)]


def reason(description):
    """The text of the section, without HTML comments and the footer that agents add."""
    text = re.sub(r"<!--.*?(-->|\Z)", "", description or "", flags=re.S).replace("\r", "")
    match = re.search(rf"^#+[ \t]*{SECTION}[ \t]*$(.*?)(?=^#+[ \t]|\Z)", text, flags=re.S | re.M | re.I)
    return match[1].split("🤖")[0].strip() if match else ""


def unexplained(files, text):
    """Each file must be named, by path or by a folder ending in `/`, so an old reason does not cover a later change."""
    folders = [word for word in re.split(r"[\s`()\[\],;:]+", text) if len(word) > 1 and word.endswith("/")]
    return [f for f in files
            if not re.search(rf"(?<![\w./-]){re.escape(f['filename'])}(?![\w/-])", text)
            and not any(f["filename"].startswith(folder) for folder in folders)]


def only_dependabot(pr, commits):
    """Dependabot cannot write a reason. A commit by anyone else on its branch ends the exception."""
    return pr["user"]["login"] == DEPENDABOT and all(
        (c["author"] or {}).get("login") == DEPENDABOT and c["commit"]["verification"]["verified"] for c in commits)


def code(name):
    """File names come from the pull request, so nothing in them may act as Markdown, HTML or a mention."""
    return "<code>" + re.sub(r"[^A-Za-z0-9./-]", lambda m: f"&#{ord(m[0])};", name) + "</code>"


def report(pr, files, missing, exempt):
    # Removed and changed files first: a new test is rarely the problem.
    rows = sorted(files, key=lambda f: ({"removed": 0, "renamed": 1, "modified": 2}.get(f["status"], 3), f["filename"]))
    names = {f["filename"] for f in missing}
    lines = [f"## ⚠️ This pull request changes {len(files)} test or CI file{'s' if len(files) > 1 else ''}", "",
             "Check that no test or CI check was weakened, skipped or removed to get a green result.", "",
             "| File | Change | Lines | Explained |", "|---|---|---|---|"]
    for f in rows[:SHOWN]:
        anchor = hashlib.sha256(f["filename"].encode()).hexdigest()
        name = code(f["filename"])
        if f.get("previous_filename"):
            name = f"{code(f['previous_filename'])} → {name}"
        status = f"**{f['status']}**" if f["status"] in ("removed", "renamed") else f["status"]
        explained = "Dependabot" if exempt else "❌ no" if f["filename"] in names else "yes"
        lines.append(f"| {name} ([diff]({pr['html_url']}/files#diff-{anchor})) | {status} "
                     f"| +{f['additions']} −{f['deletions']} | {explained} |")
    if len(rows) > SHOWN:
        lines.append(f"\n…and {len(rows) - SHOWN} more.")
    if exempt:
        lines += ["", "All commits are from Dependabot, so no explanation is needed."]
    elif missing:
        lines += ["", f"**The check fails** until the description has a section `## {SECTION}` that names each file, or its "
                  "folder with a `/` at the end, and says why it changes."]
    else:
        lines += ["", f"The reasons are in the description, under **{SECTION}**. The check only sees that they exist, "
                  "not that they are good."]
    return "\n".join(lines)


def show(repo, number, text):
    """One label and one comment, updated in place. Both go away when nothing covered is left."""
    issue = f"repos/{repo}/issues/{number}"
    comments = [c for c in api(f"{issue}/comments?per_page=100") if c["user"]["login"] == BOT and MARKER in c["body"]]
    labelled = any(label["name"] == LABEL for label in api(f"{issue}/labels?per_page=100"))
    if not text:
        for comment in comments:
            api(f"repos/{repo}/issues/comments/{comment['id']}", "DELETE")
        if labelled:
            api(f"{issue}/labels/{LABEL.replace('⚠', '%E2%9A%A0').replace(' ', '%20')}", "DELETE")
        return
    if not labelled:
        if not any(label["name"] == LABEL for label in api(f"repos/{repo}/labels?per_page=100")):
            api(f"repos/{repo}/labels", "POST", name=LABEL, color="d93f0b", description="Changes tests or CI: review those files")
        api(f"{issue}/labels", "POST", labels=[LABEL])
    body = f"{MARKER}\n{text}"
    if comments:
        api(f"repos/{repo}/issues/comments/{comments[0]['id']}", "PATCH", body=body)
    else:
        api(f"{issue}/comments", "POST", body=body)


def main(env):
    repo, number = env["GITHUB_REPOSITORY"], env["PR"]
    # Read live, not from the event: the last run then always judges the latest description.
    pr = api(f"repos/{repo}/pulls/{number}")
    changed = api(f"repos/{repo}/pulls/{number}/files?per_page=100")
    if len(changed) != pr["changed_files"]:
        print(f"::error::GitHub listed {len(changed)} of {pr['changed_files']} changed files, so this check cannot judge them.")
        return 1
    files = covered(changed, COVERED + env.get("EXTRA_PATHS", "").split())
    exempt = bool(files) and only_dependabot(pr, api(f"repos/{repo}/pulls/{number}/commits?per_page=100"))
    missing = [] if exempt else unexplained(files, reason(pr["body"]))
    text = report(pr, files, missing, exempt) if files else ""
    with open(env["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write((text or "No test or CI files changed.") + "\n")
    show(repo, number, text)
    if missing:
        print(f"::error title=Unexplained test or CI changes::{len(missing)} test or CI files are not explained under "
              f"'## {SECTION}' in the description. The comment on the pull request lists them.")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(os.environ))
