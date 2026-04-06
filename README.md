# RSS + GitHub Review Scripts

Cron job scripts for Hermes Agent: RSS-driven self-improvement and GitHub repo learning.

## Tools (RSS Improvement Pipeline)

### `tools/rss_improvement_planner.py`
Daily RSS/Atom feed scanner. Fetches 20 AI/ML research feeds (arXiv, HuggingFace, DeepMind, etc.), scores articles 0-10 for Hermes relevance via LLM, generates a ranked improvement plan.

**Schedule**: `0 6 * * *` (daily 06:00 UTC)

### `tools/rss_improvement_executor.py`
Hourly executor. Picks the top pending item from the improvement plan, generates implementation code via LLM, writes files to codebase, validates syntax, commits to git.

**Schedule**: `every 60m`

## Scripts (GitHub Review)

### `scripts/github_repo_reviewer.py`
Clones external repos, runs Hermes agent to study architectures/patterns, saves learning notes. Budget: 2 repos per run with 5-minute timeout.

### `scripts/run_hermes_repo_learn.sh`
Bash wrapper with flock-based locking for the repo reviewer.

## Deployment

- `~/.hermes/tools/rss_improvement_planner.py`
- `~/.hermes/tools/rss_improvement_executor.py`
- `~/.hermes/scripts/github_repo_reviewer.py`
- `~/.hermes/scripts/run_hermes_repo_learn.sh`

## Architecture

```
RSS Planner (daily) ──► improvement_plan.json ──► RSS Executor (hourly)
                                                          │
GitHub Reviewer (30m) ──► learning_notes/ ◄──────────────┘
```
