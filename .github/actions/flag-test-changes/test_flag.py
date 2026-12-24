import pytest

import flag

DOC = "## Test and CI changes\n"


def file(name, status="modified", **extra):
    return {"filename": name, "status": status, "additions": 1, "deletions": 2, **extra}


@pytest.mark.parametrize("name", [
    ".github/workflows/ci.yaml", "tests/e2e.sh", "gitops/ops-agent/tests/fixture/a.yaml", "src/test_app.py", "conftest.py"])
def test_covers_tests_and_ci(name):
    assert flag.covered([file(name)], flag.COVERED)


@pytest.mark.parametrize("name", ["src/app.py", "gitops/logs/loki.yaml", "latest/x.py", "docs/contests/a.md", "README.md"])
def test_leaves_other_files_alone(name):
    assert not flag.covered([file(name)], flag.COVERED)


def test_covers_a_test_that_is_moved_away():
    assert flag.covered([file("old/a.py", "renamed", previous_filename="tests/a.py")], flag.COVERED)


@pytest.mark.parametrize("description", [
    None, "", "tests/a.py changed", DOC, DOC + "<!-- tests/a.py: why -->", DOC + "<!-- tests/a.py",
    DOC + "🤖 Generated, see tests/a.py", DOC + "\n## Other\ntests/a.py", DOC + "tests/b.py: new name",
    DOC + "sub/tests/a.py: other file", DOC + "tests: cleanup", DOC + "/ all"])
def test_needs_a_reason_for_each_file(description):
    assert flag.unexplained([file("tests/a.py")], flag.reason(description))


@pytest.mark.parametrize("description", [
    DOC + "- `tests/a.py`: the port changed.", "Intro\r\n\r\n### test and ci changes\r\ntests/a.py.\r\n## Next",
    DOC + "[tests/a.py](https://example.com): why", DOC + "Everything in `tests/` moves to pytest."])
def test_accepts_a_reason(description):
    assert not flag.unexplained([file("tests/a.py")], flag.reason(description))


def test_naming_one_file_does_not_cover_its_folder():
    files = [file("tests/a.py"), file("tests/b.py")]
    assert flag.unexplained(files, flag.reason(DOC + "tests/a.py: why")) == [files[1]]


def test_file_names_cannot_inject_markdown():
    assert flag.code("tests/@bob|<b>`_x_\n") == "<code>tests/&#64;bob&#124;&#60;b&#62;&#96;&#95;x&#95;&#10;</code>"


class GitHub:
    """Keeps one pull request in memory and answers the calls flag.py makes."""

    def __init__(self, files, body="", user="dev", commits=()):
        self.pr = {"body": body, "user": {"login": user}, "changed_files": len(files), "html_url": "https://x/pull/7"}
        self.files, self.commits, self.labels, self.known, self.comments = files, list(commits), [], [], []

    def __call__(self, path, method="GET", **fields):
        path = path.removeprefix("repos/o/r/").split("?")[0]
        match method, path:
            case "GET", "pulls/7": return self.pr
            case "GET", "pulls/7/files": return self.files
            case "GET", "pulls/7/commits": return self.commits
            case "GET", "issues/7/comments": return self.comments
            case "GET", "issues/7/labels": return self.labels
            case "GET", "labels": return self.known
            case "POST", "labels": self.known.append(fields)
            case "POST", "issues/7/labels": self.labels += [{"name": name} for name in fields["labels"]]
            case "DELETE", "issues/7/labels/%E2%9A%A0%20touches-tests": self.labels.clear()
            case "POST", "issues/7/comments": self.comments.append({"id": 1, "user": {"login": flag.BOT}, **fields})
            case "PATCH", "issues/comments/1": self.comments[-1].update(fields)
            case "DELETE", "issues/comments/1": self.comments.pop()
            case _: raise AssertionError((method, path))


@pytest.fixture
def run(monkeypatch, tmp_path):
    def run(github, extra=""):
        monkeypatch.setattr(flag, "api", github)
        return flag.main({"GITHUB_REPOSITORY": "o/r", "PR": "7", "EXTRA_PATHS": extra,
                          "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")})
    return run


def test_life_of_a_pull_request(run):
    github = GitHub([file("tests/a.py", "removed"), file("src/a.py")])
    assert run(github) == 1
    assert github.labels == [{"name": flag.LABEL}]
    assert "**removed**" in github.comments[0]["body"] and "src/a.py" not in github.comments[0]["body"]

    github.pr["body"] = DOC + "tests/a.py: the feature is gone"
    assert run(github) == 0
    assert len(github.comments) == 1 and "❌" not in github.comments[0]["body"]

    github.files.append(file("tests/b.py"))
    github.pr["changed_files"] = 3
    assert run(github) == 1

    github.files, github.pr["changed_files"] = [file("src/a.py")], 1
    assert run(github) == 0
    assert not github.labels and not github.comments


def test_leaves_a_comment_by_someone_else(run):
    github = GitHub([file("src/a.py")])
    github.comments = [{"id": 5, "user": {"login": "dev"}, "body": flag.MARKER}]
    assert run(github) == 0 and github.comments


def test_extra_paths(run):
    assert run(GitHub([file("scripts/smoke.py")])) == 0
    assert run(GitHub([file("scripts/smoke.py")]), extra="scripts/*\n") == 1


def test_fails_when_github_does_not_list_every_file(run):
    github = GitHub([file("src/a.py")])
    github.pr["changed_files"] = 3001
    assert run(github) == 1


@pytest.mark.parametrize("author, verified, code", [(flag.DEPENDABOT, True, 0), (flag.DEPENDABOT, False, 1), ("dev", True, 1)])
def test_dependabot_needs_no_reason_for_its_own_commits(run, author, verified, code):
    commits = [{"author": {"login": login}, "commit": {"verification": {"verified": signed}}}
               for login, signed in [(flag.DEPENDABOT, True), (author, verified)]]
    github = GitHub([file(".github/workflows/ci.yaml")], user=flag.DEPENDABOT, commits=commits)
    assert run(github) == code
    assert github.labels
