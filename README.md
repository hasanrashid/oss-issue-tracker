# OSS Issue Tracker

Automated daily GitHub issue scraper & single tracker with takeover-candidate detection and a live GitHub Pages dashboard.

**Live Tracker:** https://hasanrashid.github.io/oss-issue-tracker/

## How It Works

1. **Daily Scrape ([.github/workflows/daily-scrape.yml](.github/workflows/daily-scrape.yml)):** Runs daily via GitHub Actions (`scripts/aggregate_issues.py`) to discover open, unassigned, triaged issues across core, AI/ML, agent/MCP, and general OSS repositories.
2. **Single Tracker ([issue_tracker.csv](issue_tracker.csv)):** Refreshes all non-closed tracked issues and updates their lifecycle status:
   - `New` — newly discovered today and unclaimed
   - `Available` — previously discovered, still open and unclaimed
   - `Takeover Candidate` — someone expressed intent to work on it >7 days ago with no open PR since
   - `Taken` — assigned, has an open linked PR, or claimed within the last 7 days
   - `Stale` / `Blocked` — locked or labeled stale/blocked
   - `Closed` — closed on GitHub
3. **At-a-Glance Views:**
   - Interactive web UI at https://hasanrashid.github.io/oss-issue-tracker/ (powered by `docs/data.json`)
   - Markdown summary in [weekly_issues_digest.md](weekly_issues_digest.md)
