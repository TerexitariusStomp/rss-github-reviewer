# RSS + GitHub Review Scripts

Cron job scripts for Hermes Agent autonomous self-improvement.

## How The Agent Self-Improves

Three scripts create a continuous feedback loop that discovers knowledge from external research and codebases, then actually applies changes to its own codebase:

```
                    ┌─────────────────────────────────────────────────┐
                    │           DISCOVERY FEEDS                       │
                    │                                                 │
                    │  External Research                    External  │
                    │  (arXiv, HuggingFace,     GitHub Reviewer       │
                    │   DeepMind, etc.)       (clones 200+ repos)     │
                    │       │                        │                │
                    │       ▼                        ▼                │
                    │  RSS Planner           Learning Notes            │
                    │  (daily 06:00 UTC)    (per-repo insights)        │
                    │       │                        │                │
                    │       │          fed into next plan              │
                    │       ▼                        │                │
                    │  improvement_plan.json ◄───────┘                │
                    │  (ranked, pending items)                        │
                    │       │                                         │
                    │       ▼                                         │
                    │  SELF-IMPROVEMENT EXECUTOR                      │
                    │  (hourly)                                       │
                    │       │                                         │
                    │       ▼                                         │
                    │  [1] Picks top pending item                     │
                    │  [2] Reads target files for context             │
                    │  [3] LLM generates implementation code          │
                    │  [4] Writes files to ~/.hermes/                 │
                    │  [5] Validates Python syntax (py_compile)       │
                    │  [6] Git commits changes                        │
                    │  [7] Marks item completed                       │
                    │                                                 │
                    │       │                                         │
                    │       ▼                                         │
                    │  ╔═══════════════════════════════════╗          │
                    │  ║  Agent codebase actually           ║          │
                    │  ║  modified. New features added      ║          │
                    │  ║  or old ones patched.              ║          │
                    │  ╚═══════════════════════════════════╝          │
                    │       │                                         │
                    │       ▼                                         │
                    │  Next cycle runs with the NEW version           │
                    └─────────────────────────────────────────────────┘
```

### The Flow in Practice

1. **Research Discovery**: RSS Planner fetches 20 AI/ML research feeds daily. LLM scores each article 0-10 for relevance to Hermes (e.g., "new multi-agent patterns", "better tool routing"). High-scoring articles become concrete improvement items in `improvement_plan.json`.

2. **Code Discovery**: GitHub Reviewer clones external agent frameworks, studies their architecture, and saves what patterns/techniques could improve Hermes. These insights get synthesized into future RSS improvement plans.

3. **Self-Modification**: Every hour, the RSS Executor picks the #1 pending item from the plan. The LLM reads the actual target files, generates complete implementation code, writes them to the codebase, validates syntax, and commits to git. The agent is now running with different code.

4. **Loop Continues**: The next hour picks the next item. The next day a fresh plan is generated. The agent keeps modifying itself based on what research says is better.

## Scripts

### `tools/rss_improvement_planner.py`
Daily RSS/Atom feed scanner. Fetches 20 AI/ML research feeds (arXiv, HuggingFace, DeepMind, Google Research, etc.), scores articles 0-10 for Hermes relevance via LLM, generates a ranked improvement plan with specific actionable items.

**Input**: 20 RSS/Atom feeds  
**Output**: `~/.hermes/rss_plans/improvement_plan.json` (ranked plan with target files)  
**Cron**: `0 6 * * *` (daily 06:00 UTC)

### `tools/rss_improvement_executor.py`
Hourly self-improvement executor. Reads the plan, picks the top pending item, generates implementation code via LLM, writes files, validates Python syntax, and commits to git. Actually modifies the agent codebase.

**Steps**:
1. Read `~/.hermes/rss_plans/improvement_plan.json`, find first pending item
2. Read target files for context (up to 2000 chars each)
3. LLM generates complete implementation code (JSON response)
4. Write files to `~/.hermes/` (tools, skills, evolution core)
5. Validate with `py_compile`
6. Git commit with `rss-improve:` prefix
7. Mark item as completed in plan

**Cron**: `every 60m` (forever)

### `scripts/github_repo_reviewer.py`
Clones external repos, runs Hermes agent to study architectures/patterns, saves learning notes. Budget: 2 repos per run with 5-minute timeout.

**Input**: Repo list from `~/.hermes/cron/hermes_repo_list.txt`
**Output**: `~/.hermes/cron/learning_notes/{repo}/iter_XXX.md` + `hermes_repo_state.json` tracking
**Cron**: `every 30m`

### `scripts/run_hermes_repo_learn.sh`  
Bash wrapper with flock-based locking for the repo reviewer.

## File Locations

```
~/.hermes/
├── tools/
│   ├── rss_improvement_planner.py
│   └── rss_improvement_executor.py
├── rss_plans/
│   ├── improvement_plan.json          # Generated daily by planner
│   ├── articles_cache.json            # Cached feed results
│   └── exec_logs/                     # Executor run logs
├── cron/
│   ├── learning_notes/                # Per-repo insights
│   │   ├── {repo_name}/
│   │   │   └── iter_001_20260406.md
│   │   └── hermes_repo_state.json     # Tracking which repos done
│   └── hermes_repo_list.txt           # Repos to review
└── hermes-agent-self-evolution/       # Agent codebase (modified by executor)
    ├── evolution/core/
    ├── evolution/tools/
    └── ...
```
