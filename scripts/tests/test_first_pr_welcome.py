from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github/workflows/welcome-contributor.yml"
MARKER = "<!-- a13n-first-pr-welcome -->"
PR = {"number": 42, "state": "open", "user": {"login": "new-contributor", "type": "User"}}


def workflow():
    return yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def welcome(*, pages=(), comments=(), pr=None, current=None, error=None, branch="main"):
    script = workflow()["jobs"]["welcome"]["steps"][0]["with"]["script"]
    runner = """
import fs from 'node:fs';
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const calls = [];
const context = {
  repo: {owner: 'owner', repo: 'repo'},
  payload: {pull_request: input.pr, repository: {default_branch: input.branch}},
};
const github = {
  paginate: Object.assign(async (method, args) => {
    calls.push({action: method, ...args});
    if (input.error === method) throw new Error('API unavailable');
    return input.comments;
  }, {
    iterator: async function* (method, args) {
      calls.push({action: method, ...args});
      if (input.error === method) throw new Error('API unavailable');
      for (const data of input.pages) yield {data};
    },
  }),
  rest: {
    pulls: {get: async args => {
      calls.push({action: 'get', ...args});
      return {data: input.current};
    }},
    issues: {
      listForRepo: 'history', listComments: 'comments',
      createComment: async args => {
        calls.push({action: 'create', ...args});
        if (input.error === 'create') throw new Error('API unavailable');
        return {data: {id: 1234}};
      },
    },
    reactions: {createForIssueComment: async args => {
      calls.push({action: 'react', ...args});
      if (input.error === 'react') throw new Error('API unavailable');
      return {data: {id: 5678}};
    }},
  },
};
const AsyncFunction = Object.getPrototypeOf(async function() {}).constructor;
let error = null;
try {
  await new AsyncFunction('context', 'github', input.script)(context, github);
} catch (failure) {
  error = failure.message;
}
console.log(JSON.stringify({calls, error}));
"""
    pr = {**PR, **(pr or {})}
    result = subprocess.run(
        ["node", "--input-type=module", "-e", runner],
        input=json.dumps(
            {
                "script": script,
                "pages": pages,
                "comments": comments,
                "pr": pr,
                "current": {**pr, **(current or {})},
                "error": error,
                "branch": branch,
            }
        ),
        text=True,
        capture_output=True,
        check=True,
        cwd=ROOT,
    )
    return json.loads(result.stdout)


def creations(output):
    return [call for call in output["calls"] if call["action"] == "create"]


def test_first_pr_welcomes_draft_fork_authors():
    output = welcome(
        pages=[[{"number": 42, "pull_request": {"url": "current"}}]],
        pr={"draft": True, "head": {"repo": {"full_name": "new-contributor/repo"}}},
    )
    assert output["error"] is None
    assert [call["action"] for call in output["calls"]][-2:] == ["create", "react"]
    assert output["calls"][-1] == {
        "action": "react",
        "owner": "owner",
        "repo": "repo",
        "comment_id": 1234,
        "content": "hooray",
    }
    [comment] = creations(output)
    assert (comment["owner"], comment["repo"], comment["issue_number"]) == ("owner", "repo", 42)
    assert comment["body"].startswith(MARKER)
    assert "@new-contributor" in comment["body"]
    assert "/blob/main/CONTRIBUTING.md" in comment["body"]
    history = next(call for call in output["calls"] if call["action"] == "history")
    assert history == {
        "action": "history",
        "owner": "owner",
        "repo": "repo",
        "creator": "new-contributor",
        "state": "all",
        "sort": "created",
        "direction": "asc",
        "per_page": 100,
    }


def test_an_earlier_closed_pr_suppresses_welcome_on_later_history_pages():
    output = welcome(
        pages=[
            [{"number": n} for n in range(1, 31)],
            [{"number": 31, "state": "closed", "pull_request": {"merged_at": None}}],
        ]
    )
    assert creations(output) == []
    assert [call["action"] for call in output["calls"]] == ["get", "history"]


def test_earlier_issues_and_later_prs_do_not_suppress_the_first_pr():
    assert (
        len(
            creations(
                welcome(
                    pages=[[{"number": 1}], [{"number": 42, "pull_request": {}}, {"number": 43, "pull_request": {}}]],
                    pr={"author_association": "MEMBER"},
                )
            )
        )
        == 1
    )


def test_bot_authors_are_skipped_even_when_a_human_reruns_the_workflow():
    output = welcome(pr={"user": {"login": "dependabot[bot]", "type": "Bot"}})
    assert output["calls"] == []


def test_pr_closed_before_job_starts_is_not_welcomed():
    output = welcome(current={"state": "closed"})
    assert creations(output) == []
    assert [call["action"] for call in output["calls"]] == ["get"]


def test_rerun_is_idempotent_and_human_markers_are_not_trusted():
    body = creations(welcome())[0]["body"]
    human = {"user": {"login": "someone"}, "body": body}
    bot = {"id": 999, "user": {"login": "github-actions[bot]"}, "body": body}
    assert len(creations(welcome(comments=[human]))) == 1
    unrelated = [{"user": {"login": "github-actions[bot]"}, "body": "Different report"}] * 100
    rerun = welcome(comments=[*unrelated, human, bot])
    assert creations(rerun) == []
    assert rerun["error"] is None
    assert rerun["calls"][-1] == {
        "action": "react",
        "owner": "owner",
        "repo": "repo",
        "comment_id": 999,
        "content": "hooray",
    }
    assert creations(welcome(comments=[{**bot, "body": MARKER + "\nOld welcome copy"}])) == []
    assert len(creations(welcome(comments=[{"user": None, "body": None}]))) == 1


@pytest.mark.parametrize("method", ["history", "comments"])
def test_api_failure_stops_before_publishing(method):
    output = welcome(error=method)
    assert output["error"] == "API unavailable"
    assert creations(output) == []


def test_comment_failure_does_not_attempt_a_reaction():
    output = welcome(error="create")
    assert output["error"] == "API unavailable"
    assert all(call["action"] != "react" for call in output["calls"])


def test_reaction_failure_can_be_retried_without_posting_another_welcome():
    failed = welcome(error="react")
    assert failed["error"] == "API unavailable"
    [created] = creations(failed)
    retry = welcome(comments=[{"id": 1234, "user": {"login": "github-actions[bot]"}, "body": created["body"]}])
    assert retry["error"] is None
    assert creations(retry) == []
    assert retry["calls"][-1]["action"] == "react"
    assert retry["calls"][-1]["comment_id"] == 1234


def test_untrusted_pr_content_is_not_evaluated_or_echoed_and_default_branch_is_used():
    hostile = "${process.exit(1)} <script>alert(1)</script> @everyone"
    [comment] = creations(welcome(pr={"title": hostile, "body": hostile}, branch="release/community"))
    assert hostile not in comment["body"]
    assert "/blob/release%2Fcommunity/CONTRIBUTING.md" in comment["body"]
