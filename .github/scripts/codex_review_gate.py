import json
import os
import re
from urllib.request import Request, urlopen

BOT_ID = 199175422
BOT_LOGIN = "chatgpt-codex-connector[bot]"
CONTEXT = "Codex Review Gate"
SUMMARY_MARKER = "<!-- codex-pull-request-review-summary -->"
STATE_PATTERN = re.compile(r"<!-- codex-review-state:v1 (.*?) -->", re.DOTALL)


def evaluate(comments, head_sha):
    summaries = [
        comment
        for comment in comments
        if (comment.get("user") or {}).get("id") == BOT_ID
        and comment["user"].get("login") == BOT_LOGIN
        and SUMMARY_MARKER in (comment.get("body") or "")
    ]
    if not summaries:
        return "pending", "Waiting for Codex review"

    latest = max(summaries, key=lambda comment: (comment["updated_at"], comment["id"]))
    match = STATE_PATTERN.search(latest["body"])
    try:
        review = json.loads(match.group(1))["code_review"] if match else {}
    except (ValueError, TypeError, KeyError):
        return "pending", "Waiting for readable Codex review state"

    if not isinstance(review, dict) or review.get("commit_sha") != head_sha:
        return "pending", "Waiting for review of the latest commit"
    if review.get("status") != "completed":
        return "pending", "Codex review has not completed"
    if review.get("has_unresolved_findings") is True:
        return "failure", "Resolve Codex findings and re-run review"
    if review.get("has_unresolved_findings") is not False or not isinstance(
        review.get("has_any_findings"), bool
    ):
        return "pending", "Waiting for Codex findings status"
    return "success", "Codex review completed without unresolved findings"


def github_request(path, payload=None):
    request = Request(
        os.environ["GITHUB_API_URL"] + path,
        headers={
            "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
        data=json.dumps(payload).encode() if payload is not None else None,
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def list_comments(repository, number):
    page = 1
    while True:
        comments = github_request(
            f"/repos/{repository}/issues/{number}/comments?per_page=100&page={page}"
        )
        yield from comments
        if len(comments) < 100:
            return
        page += 1


def main():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as event_file:
        event = json.load(event_file)
    number = int(
        event.get("pull_request", event.get("issue", {})).get("number")
        or event.get("inputs", {}).get("pr_number")
    )
    if number < 1:
        raise ValueError("Invalid pull request number")
    repository = os.environ["GITHUB_REPOSITORY"]
    pr_path = f"/repos/{repository}/pulls/{number}"
    pull_request = github_request(pr_path)
    if pull_request["state"] != "open" or pull_request["base"]["ref"] != "main":
        return

    head_sha = pull_request["head"]["sha"]
    if pull_request["draft"]:
        state, description = "pending", "Pull request is still a draft"
    else:
        state, description = evaluate(list_comments(repository, number), head_sha)

    # Do not publish a result for a revision that changed during evaluation.
    current = github_request(pr_path)
    if current["state"] != "open" or current["head"]["sha"] != head_sha:
        return
    if current["base"]["ref"] != "main" or current["draft"] != pull_request["draft"]:
        return
    github_request(
        f"/repos/{repository}/statuses/{head_sha}",
        {
            "state": state,
            "context": CONTEXT,
            "description": description,
            "target_url": pull_request["html_url"],
        },
    )
    print(f"{CONTEXT}: {state} ({description})")


if __name__ == "__main__":
    main()
