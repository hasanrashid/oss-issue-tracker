"""Daily Open-Source Issue Aggregator & Tracker for GSoC / LFX / OSS Growth.

Fetches open, unassigned issues with zero linked open PRs and no recent
'claiming' comments, refreshes existing rows in `issue_tracker.csv`, and ranks
candidates by Hasan's familiarity with each repo:
- Familiar repos (already contributed): deprioritizes trivial/doc/good-first-issue
  items and surfaces bug/enhancement/help-wanted issues to move 'up'.
- New repos (GSoC / LFX / CNCF / NumFOCUS / any stack): surfaces good-first-issue /
  help-wanted / first-contribution items to learn the workflow & CI.
- Tracks issue lifecycle in `issue_tracker.csv`:
  * New: newly discovered today and clean/unclaimed
  * Available: previously discovered, still open and unclaimed
  * Taken: assigned, has an open linked PR, or claimed within the last 7 days
  * Takeover Candidate: someone expressed intent >7 days ago with no PR/activity since
  * Stale / Blocked: locked or has a stale/blocking label
  * Closed: closed on GitHub
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
DIGEST_PATH = WORKSPACE / "weekly_issues_digest.md"
CSV_PATH = WORKSPACE / "issue_tracker.csv"
DOCS_DATA_PATH = WORKSPACE / "docs" / "data.json"
GITHUB_USER = "hasanrashid"
CLAIM_DAYS = 7

# Curated AI/ML: Model Training, Fine-Tuning & Core ML repos
AI_ML_TRAINING_REPOS = [
    "huggingface/transformers",
    "huggingface/trl",
    "huggingface/peft",
    "pytorch/torchtune",
    "scikit-learn/scikit-learn",
    "keras-team/keras",
    "Lightning-AI/pytorch-lightning",
    "vllm-project/vllm",
]

# Curated AI/ML: Agent Building, Tool Use, MCP Creation, RAG & LLM Orchestration repos
AI_ML_AGENT_REPOS = [
    "langchain-ai/langgraph",
    "pydantic/pydantic-ai",
    "run-llama/llama_index",
    "crewAIInc/crewAI",
    "microsoft/autogen",
    "modelcontextprotocol/python-sdk",
    "modelcontextprotocol/typescript-sdk",
    "modelcontextprotocol/servers",
    "modelcontextprotocol/inspector",
    "jlowin/fastmcp",
    "stanfordnlp/dspy",
    "agno-agi/agno",
]

AI_ML_CORE_REPOS = {
    "sktime/sktime",
    "pandas-dev/pandas",
    "numpy/numpy",
    "pola-rs/polars",
    "dask/dask",
}

# Always-included core repos requested by Hasan
PINNED_REPOS = [
    "matplotlib/matplotlib",
    "pandas-dev/pandas",
    "numpy/numpy",
    "grafana/grafana",
]

# Curated starter & level-up pool across stacks + GSoC/LFX/NumFOCUS/CNCF orgs.
# Users can freely add/remove repos here.
TARGET_REPOS = [
    # Always-included core repos
    *PINNED_REPOS,
    # Familiar / Prior-PR repos (also auto-detected from PR history)
    "sktime/sktime",
    "tektoncd/cli",
    # AI/ML: Model Training & Agent Building
    *AI_ML_TRAINING_REPOS,
    *AI_ML_AGENT_REPOS,
    # Multi-stack / Any-Area GSoC, LFX, Data, Web, DevOps, CLI & Systems repos
    "open-telemetry/opentelemetry-python",
    "ClickHouse/clickhouse-connect",
    "apache/superset",
    "frictionlessdata/frictionless-py",
    "pola-rs/polars",
    "pydantic/pydantic",
    "dask/dask",
    "OSGeo/grass",
    "fastapi/fastapi",
    "pallets/flask",
    "cli/cli",
    "astral-sh/ruff",
    "prometheus/prometheus",
    "home-assistant/core",
    "vercel/next.js",
]

TRAINING_PATTERN = re.compile(
    r"\b("
    r"train(?:ing|er)?|fine[- ]?tun(?:e|ing)?|finetun(?:e|ing)?|"
    r"lora|qlora|peft|rlhf|sft|dpo|grpo|ppo|"
    r"gradient|optimizer|backprop|quantiz(?:e|ation)|distill(?:ation)?|"
    r"pretrain(?:ed|ing)?|tokenizer|embedding|forecaster|timesfm|pytorch|"
    r"neural[- ]network|multilabel|partial_fit"
    r")\b",
    re.IGNORECASE,
)

AGENT_PATTERN = re.compile(
    r"\b("
    r"agent(?:ic|s)?|mcp|fastmcp|modelcontextprotocol|tool[- _]?call(?:ing)?|function[- _]?call(?:ing)?|"
    r"langgraph|rag|retriev(?:al|er)|multi[- ]?agent|orchestrat(?:e|ion)|"
    r"llm|handoff|guardrail|structured[- ]output"
    r")\b",
    re.IGNORECASE,
)

STARTER_LABELS = {
    "good first issue",
    "good-first-issue",
    "first-timers-only",
    "first contribution",
    "first-contribution",
    "contributions welcome",
    "contributions-welcome",
    "help wanted",
    "help-wanted",
    "👶 good first issue",
    "🙋 help from community wanted",
    "🧒 good second issue",
    "good second issue",
    "community help wanted",
    "stat:contributions welcome",
    "community contribution",
    "prs welcome",
    "sprintable",
    "sprintable - c",
}

STARTER_QUERY_LABELS = (
    '"good first issue","help wanted","first-timers-only","contributions welcome",'
    '"contributions-welcome","👶 good first issue","🙋 help from community wanted",'
    '"community help wanted","stat:contributions welcome","community contribution",'
    '"prs welcome","sprintable"'
)

TRIVIAL_HINTS = (
    "doc",
    "docs",
    "documentation",
    "typo",
    "good first issue",
    "good-first-issue",
    "first-timers-only",
)

LEVEL_UP_LABELS = {"bug", "enhancement", "feature", "help wanted", "help-wanted"}

CLAIM_PATTERNS = re.compile(
    r"\b("
    r"i'?ll work on|i would like to work|i'?d like to work|can i work on|may i work on|i want to work on|"
    r"interested in working|would like to contribute|like to contribute|"
    r"working on this|working on a fix|working on a pr|i'?m working on|i am working|"
    r"assign (this )?to me|can i be assigned|please assign|"
    r"can i take|taking this|pick(ing)? this up|i'?ll take this|claim(ing)? this|"
    r"i'?m on it|looking into this|give this a try|have a fix|opened a pr|submitted a pr|draft pr|"
    r"i'?ll open a pr|will open a pr|creating a pr"
    r")\b|/pull/\d+",
    re.IGNORECASE,
)

# Labels indicating an issue is NOT yet triaged or NOT ready for contribution
BLOCKING_LABEL_PATTERNS = (
    "needs-triage",
    "needs:triage",
    "needs triage",
    "untriaged",
    "awaiting-triage",
    "awaiting triage",
    "triage/needs-confirmation",
    "triage review",
    "status: needs triage",
    "status: needs confirmation",
    "status: needs comment",
    "needs comment",
    "needs discussion",
    "needs-discussion",
    "needs decision",
    "needs-decision",
    "needs info",
    "needs-info",
    "needs more info",
    "more-info-needed",
    "awaiting-more-evidence",
    "needs clarification",
    "needs reproducible code",
    "repro needed",
    "needs-repro",
    "needs:repro",
    "won't fix",
    "wontfix",
    "duplicate",
    "invalid",
    "blocked",
    "on-hold",
    "on hold",
    "lifecycle/frozen",
    "lifecycle/stale",
    "stale",
)

BOT_LOGINS = {"github-actions", "dependabot", "k8s-ci-robot", "stale", "coderabbitai"}


def _load_token_from_dotenv() -> str:
    env_path = WORKSPACE / ".env"
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() in ("GITHUB_TOKEN", "GH_TOKEN"):
            return val.strip().strip('"').strip("'")
    return ""


def get_gh_token() -> str:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or _load_token_from_dotenv()
    if token:
        return token.strip()
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True, stderr=subprocess.DEVNULL).strip()
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(
            "No GitHub token found. Set GITHUB_TOKEN in environment or "
            f"{WORKSPACE / '.env'}, or authenticate with `gh auth login`."
        ) from exc


def gh_get(url: str, token: str):
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "hasan-oss-issue-aggregator",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gh_graphql(query: str, variables: dict, token: str) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "hasan-oss-issue-aggregator",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_familiar_repos(token: str) -> dict[str, int]:
    """Return {owner/repo: pr_count} for repos where Hasan has merged or open PRs."""
    q = urllib.parse.quote(f"author:{GITHUB_USER} type:pr")
    data = gh_get(f"https://api.github.com/search/issues?q={q}&per_page=100", token)
    counts: dict[str, int] = {}
    for item in data.get("items", []):
        repo = item["repository_url"].split("/repos/")[-1]
        merged = bool(item.get("pull_request", {}).get("merged_at"))
        if item["state"] == "open" or merged:
            counts[repo] = counts.get(repo, 0) + 1
    return counts


ISSUE_FIELDS_FRAGMENT = """
fragment IssueFields on Issue {
  number
  title
  url
  state
  locked
  createdAt
  updatedAt
  repository { nameWithOwner stargazerCount primaryLanguage { name } }
  assignees(first: 3) { totalCount nodes { login } }
  labels(first: 10) { nodes { name } }
  comments(last: 25) {
    nodes { body createdAt author { login } }
  }
  timelineItems(itemTypes: [CROSS_REFERENCED_EVENT, CONNECTED_EVENT], first: 20) {
    nodes {
      ... on CrossReferencedEvent {
        source {
          ... on PullRequest { number url state isDraft }
        }
      }
      ... on ConnectedEvent {
        subject {
          ... on PullRequest { number url state isDraft }
        }
      }
    }
  }
}
"""

GRAPHQL_ISSUES = ISSUE_FIELDS_FRAGMENT + """
query($q: String!) {
  search(query: $q, type: ISSUE, first: 15) {
    nodes {
      ...IssueFields
    }
  }
}
"""

GRAPHQL_GLOBAL_ISSUES = ISSUE_FIELDS_FRAGMENT + """
query($q: String!) {
  search(query: $q, type: ISSUE, first: 35) {
    nodes {
      ...IssueFields
    }
  }
}
"""


def get_open_linked_pr(node: dict) -> dict | None:
    for ev in node.get("timelineItems", {}).get("nodes", []):
        pr = ev.get("source") or ev.get("subject") or {}
        if pr.get("state") == "OPEN":
            return pr
    return None


def has_open_linked_pr(node: dict) -> bool:
    return get_open_linked_pr(node) is not None


def find_blocking_label(node: dict) -> str | None:
    raw_labels = [l["name"] for l in node.get("labels", {}).get("nodes", [])]
    for raw in raw_labels:
        lbl = raw.lower()
        if lbl == "triage/accepted":
            continue
        if any(pat in lbl for pat in BLOCKING_LABEL_PATTERNS):
            return raw
    return None


def is_ready_for_contribution(node: dict) -> bool:
    """Return True if the issue is unlocked and has no untriaged/blocking labels."""
    if node.get("locked"):
        return False
    return find_blocking_label(node) is None


def _is_human_comment(comment: dict) -> bool:
    author = ((comment.get("author") or {}).get("login") or "").lower()
    if not author or author == GITHUB_USER.lower():
        return False
    return not (author in BOT_LOGINS or author.endswith("[bot]") or author.endswith("-bot"))


def analyze_issue_status(node: dict, claim_days: int = CLAIM_DAYS) -> tuple[str, str]:
    """Determine (status, notes) for an issue node.

    Statuses: Closed, Taken, Stale, Blocked, Takeover Candidate, Available.
    """
    if node.get("state") == "CLOSED":
        return "Closed", "Issue closed on GitHub"

    assignees_info = node.get("assignees", {})
    if assignees_info.get("totalCount", 0) > 0:
        logins = [a.get("login", "") for a in assignees_info.get("nodes", []) if a.get("login")]
        who = ", ".join(f"@{l}" for l in logins) if logins else "contributor"
        return "Taken", f"Assigned to {who}"

    open_pr = get_open_linked_pr(node)
    if open_pr:
        pr_num = open_pr.get("number")
        prefix = "Open draft PR" if open_pr.get("isDraft") else "Open PR"
        return "Taken", f"{prefix} #{pr_num}" if pr_num else prefix

    if node.get("locked"):
        return "Blocked", "Issue locked"

    blocking_lbl = find_blocking_label(node)
    if blocking_lbl:
        if "stale" in blocking_lbl.lower():
            return "Stale", f"Label: {blocking_lbl}"
        return "Blocked", f"Label: {blocking_lbl}"

    now = dt.datetime.now(dt.timezone.utc)
    human_comments = [c for c in node.get("comments", {}).get("nodes", []) if _is_human_comment(c)]
    human_comments.sort(key=lambda c: c["createdAt"])

    claim_comments = [c for c in human_comments if CLAIM_PATTERNS.search(c.get("body") or "")]
    if claim_comments:
        latest_claim = claim_comments[-1]
        claim_dt = dt.datetime.fromisoformat(latest_claim["createdAt"].replace("Z", "+00:00"))
        claim_author = (latest_claim.get("author") or {}).get("login") or "someone"
        days_since_claim = (now - claim_dt).days

        if days_since_claim <= claim_days:
            return "Taken", f"Claimed by @{claim_author} ({days_since_claim}d ago)"

        later_comments = [
            c for c in human_comments
            if dt.datetime.fromisoformat(c["createdAt"].replace("Z", "+00:00")) > claim_dt
        ]
        if not later_comments:
            return (
                "Takeover Candidate",
                f"Claimed by @{claim_author} {days_since_claim}d ago; no PR or activity since",
            )
        last_dt = dt.datetime.fromisoformat(later_comments[-1]["createdAt"].replace("Z", "+00:00"))
        days_since_last = (now - last_dt).days
        return (
            "Takeover Candidate",
            f"Claimed by @{claim_author} {days_since_claim}d ago; no PR (last comment {days_since_last}d ago)",
        )

    return "Available", "Clean & unclaimed"


def has_recent_claim(node: dict, days: int = CLAIM_DAYS) -> bool:
    """Return True if a human expressed intent to work on this within the last `days` days."""
    status, _ = analyze_issue_status(node, claim_days=days)
    return status == "Taken"


def classify_track(repo: str, title: str, labels: list[str]) -> str:
    """Categorize an issue into an AI/ML skill track or General OSS."""
    text = f"{title} {' '.join(labels)}"
    has_training_kw = bool(TRAINING_PATTERN.search(text))
    has_agent_kw = bool(AGENT_PATTERN.search(text))

    if repo in AI_ML_TRAINING_REPOS:
        return "AI/ML: Agents & LLM" if (has_agent_kw and not has_training_kw) else "AI/ML: Model Training"
    if repo in AI_ML_AGENT_REPOS or "mcp" in repo.lower():
        return "AI/ML: Model Training" if (has_training_kw and not has_agent_kw) else "AI/ML: Agents & LLM"
    if has_agent_kw:
        return "AI/ML: Agents & LLM"
    if has_training_kw:
        return "AI/ML: Model Training"
    if repo in AI_ML_CORE_REPOS:
        return "AI/ML: Core ML & Data"
    return "General OSS"


def score_issue(node: dict, familiar_count: int, repo: str) -> tuple[int, str, str, list[str]]:
    raw_labels = [l["name"] for l in node.get("labels", {}).get("nodes", [])]
    labels = [l.lower() for l in raw_labels]
    title_low = node["title"].lower()
    is_trivial = any(any(h in lbl for h in TRIVIAL_HINTS) for lbl in labels) or any(
        w in title_low for w in ("typo", "broken link", "docstring")
    )
    has_starter = any(lbl in STARTER_LABELS for lbl in labels)
    has_level_up = any(lbl in LEVEL_UP_LABELS for lbl in labels)
    track = classify_track(repo, node["title"], raw_labels)

    score = 50
    if familiar_count > 0:
        mode = "LEVEL-UP (Familiar Repo)"
        if is_trivial:
            score -= 35  # Deprioritize trivial issues where already contributed
        if has_level_up and not is_trivial:
            score += 30
        if "bug" in labels or "enhancement" in labels:
            score += 15
    else:
        mode = "STARTER (New Repo)"
        if has_starter:
            score += 30
        if is_trivial:
            score += 10  # Trivial issues are fine for learning a new repo

    # Boost pinned core repos so matplotlib, pandas, numpy, and grafana stay visible
    if repo in PINNED_REPOS:
        score += 20

    # Boost AI/ML skill-building tracks (model training, agents, core ML)
    if track in ("AI/ML: Model Training", "AI/ML: Agents & LLM"):
        score += 25
    elif track == "AI/ML: Core ML & Data":
        score += 15

    # Prefer fresher activity
    updated = dt.datetime.fromisoformat(node["updatedAt"].replace("Z", "+00:00"))
    age_days = (dt.datetime.now(dt.timezone.utc) - updated).days
    if age_days <= 30:
        score += 10
    elif age_days > 365:
        score -= 10

    return score, mode, track, raw_labels


def load_tracker_rows() -> list[dict[str, str]]:
    """Load existing rows from issue_tracker.csv and backfill any missing columns."""
    if not CSV_PATH.exists():
        return []
    with CSV_PATH.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    for row in rows:
        if not row.get("TRACK"):
            lbls = [l.strip() for l in (row.get("LABELS") or "").split(",") if l.strip()]
            row["TRACK"] = classify_track(row.get("REPO", ""), row.get("TITLE", ""), lbls)
        row.setdefault("LAST_CHECKED", "")
        row.setdefault("NOTES", "")
    return rows


CSV_FIELDNAMES = [
    "DATE_FOUND",
    "REPO",
    "LANGUAGE",
    "MODE",
    "TRACK",
    "SCORE",
    "ISSUE_NUM",
    "TITLE",
    "LABELS",
    "UPDATED",
    "STATUS",
    "LAST_CHECKED",
    "NOTES",
    "URL",
]


def save_tracker_rows(rows: list[dict[str, str]]) -> bool:
    """Write all tracker rows to issue_tracker.csv."""
    try:
        with CSV_PATH.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDNAMES, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return True
    except PermissionError:
        print(f"[WARN] Could not write {CSV_PATH} (file may be open in another program).")
        return False


_ISSUE_URL_RE = re.compile(r"https://github\.com/([^/]+)/([^/]+)/issues/(\d+)")


def parse_issue_url(url: str) -> tuple[str, str, int] | None:
    m = _ISSUE_URL_RE.match((url or "").strip())
    if not m:
        return None
    return m.group(1), m.group(2), int(m.group(3))


def refresh_existing_tracker(rows: list[dict[str, str]], token: str, today_str: str) -> list[dict[str, str]]:
    """Re-check open issues in issue_tracker.csv and update their status in place.

    Returns a list of meaningful status-change records for the daily digest.
    """
    to_check: list[tuple[dict[str, str], str, str, int]] = []
    for row in rows:
        if row.get("STATUS") == "Closed":
            continue
        parsed = parse_issue_url(row.get("URL", ""))
        if parsed:
            to_check.append((row, *parsed))

    changes: list[dict[str, str]] = []
    batch_size = 20
    for start in range(0, len(to_check), batch_size):
        batch = to_check[start : start + batch_size]
        parts = []
        for idx, (_, owner, repo_name, num) in enumerate(batch):
            safe_owner = owner.replace('"', "")
            safe_repo = repo_name.replace('"', "")
            parts.append(
                f'i{idx}: repository(owner: "{safe_owner}", name: "{safe_repo}") '
                f"{{ issue(number: {num}) {{ ...IssueFields }} }}"
            )
        query = ISSUE_FIELDS_FRAGMENT + "\nquery {\n  " + "\n  ".join(parts) + "\n}"
        try:
            res = gh_graphql(query, {}, token)
        except Exception as exc:
            print(f"[WARN] tracker refresh batch {start // batch_size + 1}: {exc}")
            continue

        data = res.get("data") or {}
        for idx, (row, _, _, _) in enumerate(batch):
            repo_data = data.get(f"i{idx}") or {}
            node = repo_data.get("issue")
            if not node:
                continue

            old_status = row.get("STATUS", "New")
            new_status, notes = analyze_issue_status(node)
            if new_status == "Available" and row.get("DATE_FOUND") == today_str and old_status == "New":
                new_status = "New"

            raw_labels = [l["name"] for l in node.get("labels", {}).get("nodes", [])]
            row["LABELS"] = ", ".join(raw_labels[:5])
            row["UPDATED"] = node["updatedAt"][:10]
            row["STATUS"] = new_status
            row["LAST_CHECKED"] = today_str
            row["NOTES"] = notes

            if old_status != new_status and not (old_status == "New" and new_status == "Available"):
                changes.append(
                    {
                        "REPO": row.get("REPO", ""),
                        "ISSUE_NUM": row.get("ISSUE_NUM", ""),
                        "TITLE": row.get("TITLE", ""),
                        "OLD_STATUS": old_status,
                        "NEW_STATUS": new_status,
                        "NOTES": notes,
                        "URL": row.get("URL", ""),
                    }
                )
    return changes


def build_candidate(
    node: dict,
    repo: str,
    fam_cnt: int,
    status: str,
    notes: str,
    today_str: str,
    mode_override: str | None = None,
) -> dict:
    score, mode, track, labels = score_issue(node, fam_cnt, repo)
    if mode_override:
        mode = mode_override
    lang = (node.get("repository", {}).get("primaryLanguage") or {}).get("name") or "Mixed"
    return {
        "DATE_FOUND": today_str,
        "REPO": repo,
        "LANGUAGE": lang,
        "MODE": mode,
        "TRACK": track,
        "SCORE": score,
        "ISSUE_NUM": f"#{node['number']}",
        "TITLE": node["title"],
        "LABELS": ", ".join(labels[:5]),
        "UPDATED": node["updatedAt"][:10],
        "STATUS": "New" if status == "Available" else status,
        "LAST_CHECKED": today_str,
        "NOTES": notes,
        "URL": node["url"],
    }


def discover_trending_repos(token: str, known_repos: set[str], limit: int = 15) -> list[str]:
    """Dynamically discover active GitHub repositories matching Hasan's stack."""
    since = (dt.date.today() - dt.timedelta(days=14)).isoformat()
    repo_queries = [
        f"stars:>=300 archived:false pushed:>={since} language:Python (topic:machine-learning OR topic:llm OR topic:data-science OR topic:api OR topic:cli)",
        f"stars:>=150 archived:false pushed:>={since} (mcp OR fastmcp OR \"ai agent\" OR langgraph OR rag) in:name,description,topics",
        f"stars:>=300 archived:false pushed:>={since} (topic:observability OR topic:opentelemetry OR topic:kubernetes OR topic:sql OR topic:testing)",
    ]
    found: list[str] = []
    seen = set(known_repos)
    for rq in repo_queries:
        try:
            q = urllib.parse.quote(rq)
            data = gh_get(f"https://api.github.com/search/repositories?q={q}&sort=updated&order=desc&per_page=10", token)
            for item in data.get("items", []):
                full_name = item.get("full_name")
                if not full_name or full_name in seen or not item.get("has_issues", True):
                    continue
                seen.add(full_name)
                found.append(full_name)
                if len(found) >= limit:
                    return found
        except Exception as exc:
            print(f"[WARN] repo discovery: {exc}")
    return found


def _append_issue_table(lines: list[str], heading: str, items: list[dict], include_status: bool = True) -> None:
    lines.extend(["", heading, ""])
    if not items:
        lines.append("_None right now._")
        return
    if include_status:
        lines.extend(
            [
                "| Score | Status | Track | Repo | Lang | Issue | Labels | Updated | Notes | Link |",
                "|---:|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for c in items:
            t = str(c["TITLE"]).replace("|", "\\|")
            notes = str(c.get("NOTES") or "").replace("|", "\\|")
            lines.append(
                f"| {c['SCORE']} | {c['STATUS']} | {c['TRACK']} | `{c['REPO']}` | {c['LANGUAGE']} | "
                f"{c['ISSUE_NUM']} {t} | {c['LABELS']} | {c['UPDATED']} | {notes} | [Open]({c['URL']}) |"
            )
    else:
        lines.extend(
            [
                "| Score | Track | Repo | Lang | Issue | Labels | Updated | Link |",
                "|---:|---|---|---|---|---|---|---|",
            ]
        )
        for c in items:
            t = str(c["TITLE"]).replace("|", "\\|")
            lines.append(
                f"| {c['SCORE']} | {c['TRACK']} | `{c['REPO']}` | {c['LANGUAGE']} | "
                f"{c['ISSUE_NUM']} {t} | {c['LABELS']} | {c['UPDATED']} | [Open]({c['URL']}) |"
            )


def main() -> None:
    today_str = dt.date.today().isoformat()
    token = get_gh_token()

    # 1. Load and refresh existing tracker rows
    tracker_rows = load_tracker_rows()
    status_changes = refresh_existing_tracker(tracker_rows, token, today_str)
    existing_by_url = {row["URL"]: row for row in tracker_rows if row.get("URL")}

    # 2. Discover new / active issues across familiar, curated, trending, and global repos
    familiar = get_familiar_repos(token)
    curated_repos = set(familiar.keys()) | set(TARGET_REPOS)
    discovered_repos = discover_trending_repos(token, curated_repos, limit=15)
    all_repos = list(dict.fromkeys(list(familiar.keys()) + TARGET_REPOS + discovered_repos))
    discovered_set = set(discovered_repos)

    candidates = []
    for repo in all_repos:
        fam_cnt = familiar.get(repo, 0)
        if fam_cnt > 0:
            q = f"repo:{repo} is:issue is:open no:assignee sort:updated-desc"
        else:
            q = (
                f"repo:{repo} is:issue is:open no:assignee "
                f"label:{STARTER_QUERY_LABELS} "
                f"sort:updated-desc"
            )
        try:
            res = gh_graphql(GRAPHQL_ISSUES, {"q": q}, token)
            nodes = res.get("data", {}).get("search", {}).get("nodes", [])
            if not nodes and repo in PINNED_REPOS and fam_cnt == 0:
                fallback_q = f"repo:{repo} is:issue is:open no:assignee sort:updated-desc"
                res = gh_graphql(GRAPHQL_ISSUES, {"q": fallback_q}, token)
                nodes = res.get("data", {}).get("search", {}).get("nodes", [])
        except Exception as exc:
            print(f"[WARN] {repo}: {exc}")
            continue

        mode_override = "DISCOVERY (New Project)" if repo in discovered_set else None
        for node in nodes:
            if not node:
                continue
            status, notes = analyze_issue_status(node)
            if status not in ("Available", "Takeover Candidate"):
                continue
            c = build_candidate(node, repo, fam_cnt, status, notes, today_str, mode_override=mode_override)
            if node["url"] in existing_by_url:
                c["STATUS"] = existing_by_url[node["url"]].get("STATUS", c["STATUS"])
            candidates.append(c)

    global_queries = [
        'is:issue is:open no:assignee label:"good first issue" language:Python sort:updated-desc',
        'is:issue is:open no:assignee label:"help wanted" language:Python sort:updated-desc',
        'is:issue is:open no:assignee label:"good first issue","help wanted" language:Go sort:updated-desc',
        'is:issue is:open no:assignee label:"good first issue","help wanted" language:TypeScript sort:updated-desc',
        'is:issue is:open no:assignee label:"first-timers-only","first-contribution","contributions welcome" sort:updated-desc',
        'is:issue is:open no:assignee label:"good first issue","help wanted","enhancement" ("fine-tuning" OR "lora" OR "rlhf" OR "training" OR "dataset" OR "eval" OR "benchmark") language:Python sort:updated-desc',
        'is:issue is:open no:assignee label:"good first issue","help wanted","enhancement" ("agent" OR "tool calling" OR "mcp" OR "rag" OR "langgraph" OR "llm") language:Python sort:updated-desc',
        'is:issue is:open no:assignee label:"good first issue","help wanted","enhancement" ("mcp server" OR "fastmcp" OR "modelcontextprotocol" OR "mcp tool") sort:updated-desc',
        'is:issue is:open no:assignee label:"bug","help wanted" ("sql" OR "api" OR "pytest" OR "cli" OR "pandas" OR "fastapi") language:Python sort:updated-desc',
    ]
    for gq in global_queries:
        try:
            res = gh_graphql(GRAPHQL_GLOBAL_ISSUES, {"q": gq}, token)
            nodes = res.get("data", {}).get("search", {}).get("nodes", [])
        except Exception as exc:
            print(f"[WARN] global search: {exc}")
            continue
        for node in nodes:
            if not node:
                continue
            repo_info = node.get("repository") or {}
            if repo_info.get("stargazerCount", 0) < 200:
                continue
            repo = repo_info.get("nameWithOwner") or ""
            if not repo or familiar.get(repo, 0) > 0:
                continue
            status, notes = analyze_issue_status(node)
            if status not in ("Available", "Takeover Candidate"):
                continue
            mode_override = None if repo in curated_repos else "DISCOVERY (New Project)"
            c = build_candidate(node, repo, 0, status, notes, today_str, mode_override=mode_override)
            if node["url"] in existing_by_url:
                c["STATUS"] = existing_by_url[node["url"]].get("STATUS", c["STATUS"])
            candidates.append(c)

    candidates.sort(key=lambda x: (-x["SCORE"], -int(x["UPDATED"].replace("-", ""))))
    seen = set()
    unique = []
    for c in candidates:
        if c["URL"] not in seen:
            seen.add(c["URL"])
            unique.append(c)

    level_up = [c for c in unique if c["MODE"].startswith("LEVEL-UP")][:15]

    ai_ml_issues = []
    ai_repo_counts: dict[str, int] = {}
    for c in unique:
        if not c["TRACK"].startswith("AI/ML"):
            continue
        if "change-me" in c["TITLE"].lower():
            continue
        cnt = ai_repo_counts.get(c["REPO"], 0)
        if cnt >= 2:
            continue
        ai_repo_counts[c["REPO"]] = cnt + 1
        ai_ml_issues.append(c)
        if len(ai_ml_issues) >= 20:
            break

    ai_ml_urls = {c["URL"] for c in ai_ml_issues}

    starter = []
    repo_counts: dict[str, int] = {}
    for c in unique:
        if not c["MODE"].startswith("STARTER") or c["URL"] in ai_ml_urls:
            continue
        if "change-me" in c["TITLE"].lower():
            continue
        cnt = repo_counts.get(c["REPO"], 0)
        if cnt >= 2:
            continue
        repo_counts[c["REPO"]] = cnt + 1
        starter.append(c)
        if len(starter) >= 15:
            break

    # Dedicated Global Discovery bucket so new GitHub projects aren't crowded out
    discovery = []
    disc_repo_counts: dict[str, int] = {}
    for c in unique:
        if not c["MODE"].startswith("DISCOVERY"):
            continue
        if "change-me" in c["TITLE"].lower():
            continue
        cnt = disc_repo_counts.get(c["REPO"], 0)
        if cnt >= 2:
            continue
        disc_repo_counts[c["REPO"]] = cnt + 1
        discovery.append(c)
        if len(discovery) >= 25:
            break

    # Collect Takeover Candidates from both existing tracker and newly discovered issues
    takeover_map: dict[str, dict] = {}
    for row in tracker_rows:
        if row.get("STATUS") == "Takeover Candidate" and row.get("URL"):
            takeover_map[row["URL"]] = {
                **row,
                "SCORE": int(row.get("SCORE") or 0),
            }
    for c in unique:
        if c["STATUS"] == "Takeover Candidate":
            takeover_map.setdefault(c["URL"], c)
    takeover_candidates = sorted(
        takeover_map.values(),
        key=lambda x: (-int(x.get("SCORE") or 0), -int((x.get("UPDATED") or "0").replace("-", "") or 0)),
    )[:20]

    # 3. Merge newly discovered curated issues into the single tracker
    curated_unique = {c["URL"]: c for c in (level_up + ai_ml_issues + starter + discovery + takeover_candidates)}.values()
    new_rows = [c for c in curated_unique if c["URL"] not in existing_by_url]
    tracker_rows.extend(new_rows)
    save_tracker_rows(tracker_rows)

    # Compute tracker status counts for at-a-glance summary
    status_counts: dict[str, int] = {}
    for row in tracker_rows:
        st = row.get("STATUS") or "Unknown"
        status_counts[st] = status_counts.get(st, 0) + 1

    # 4. Write Markdown digest
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# Daily Open-Source Issue Digest ({now_str})",
        "",
        f"- **Always-Included Core Repos:** {', '.join(f'`{r}`' for r in PINNED_REPOS)}",
        f"- **Familiar Repos (contributed before — trivial issues deprioritized):** {', '.join(f'`{r}` ({n} PRs)' for r, n in familiar.items()) or 'None'}",
        f"- **Filters & Lifecycle Rules:** `is:open`, unlocked, `no:assignee`, **triaged / ready**, **0 open linked PRs**. Issues claimed within the last {CLAIM_DAYS} days are marked `Taken`; issues with a claiming comment >{CLAIM_DAYS} days ago and no PR/activity since are flagged `Takeover Candidate`.",
        "- **Tracker Snapshot (`issue_tracker.csv`):** "
        + f"**{len(tracker_rows)}** total | "
        + f"**{status_counts.get('New', 0)}** New today | "
        + f"**{status_counts.get('Available', 0)}** Available | "
        + f"**{status_counts.get('Takeover Candidate', 0)}** Takeover Candidates | "
        + f"**{status_counts.get('Taken', 0)}** Taken | "
        + f"**{status_counts.get('Stale', 0) + status_counts.get('Blocked', 0)}** Stale/Blocked | "
        + f"**{status_counts.get('Closed', 0)}** Closed",
    ]

    lines.extend(["", "## 0. Status Changes Today (Existing Tracker)", ""])
    if status_changes:
        lines.extend(
            [
                "| Repo | Issue | Change | Details | Link |",
                "|---|---|---|---|---|",
            ]
        )
        for ch in status_changes:
            t = ch["TITLE"].replace("|", "\\|")
            notes = ch["NOTES"].replace("|", "\\|")
            lines.append(
                f"| `{ch['REPO']}` | {ch['ISSUE_NUM']} {t} | {ch['OLD_STATUS']} -> **{ch['NEW_STATUS']}** | {notes} | [Open]({ch['URL']}) |"
            )
    else:
        lines.append("_No status changes among tracked issues today._")

    _append_issue_table(
        lines,
        "## 1. Takeover Candidates (Stale Claims >7d, No PR)",
        takeover_candidates,
    )
    _append_issue_table(
        lines,
        "## 2. Level-Up Issues (Familiar Repos — Code / Bugs / Enhancements Prioritized)",
        level_up,
    )
    _append_issue_table(
        lines,
        "## 3. AI / ML, Model Training, Agent Building & MCP Creation Issues",
        ai_ml_issues,
    )
    _append_issue_table(
        lines,
        "## 4. Starter Issues (Curated GSoC / LFX / OSS Repos)",
        starter,
    )
    _append_issue_table(
        lines,
        "## 5. Global Project Discovery (Dynamic GitHub-Wide Search)",
        discovery,
    )

    DIGEST_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 5. Write GitHub Pages JSON payload
    DOCS_DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    pages_payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "github_user": GITHUB_USER,
        "claim_days": CLAIM_DAYS,
        "pinned_repos": PINNED_REPOS,
        "familiar_repos": familiar,
        "counts": {
            "total": len(tracker_rows),
            "new": status_counts.get("New", 0),
            "available": status_counts.get("Available", 0),
            "takeover": status_counts.get("Takeover Candidate", 0),
            "taken": status_counts.get("Taken", 0),
            "stale_blocked": status_counts.get("Stale", 0) + status_counts.get("Blocked", 0),
            "closed": status_counts.get("Closed", 0),
        },
        "status_changes": status_changes,
        "issues": [
            {**row, "SCORE": int(row.get("SCORE") or 0)}
            for row in tracker_rows
        ],
    }
    DOCS_DATA_PATH.write_text(json.dumps(pages_payload, indent=2), encoding="utf-8")

    print(
        f"DONE: {len(level_up)} level-up + {len(ai_ml_issues)} AI/ML + {len(starter)} starter + "
        f"{len(takeover_candidates)} takeover candidates written to {DIGEST_PATH}. "
        f"Tracker: {len(tracker_rows)} total ({len(new_rows)} new, {len(status_changes)} status changes)."
    )


if __name__ == "__main__":
    main()
