"""Hermes Self-Improvement Executor - Hourly implementation of RSS-sourced improvements.

Reads the improvement plan from the RSS planner, picks the next pending item,
generates code via LLM (using config.yaml model + fallback chain), and applies it.
"""

import json
import os
import re
import subprocess
import time
import urllib.request
import urllib.error
import yaml
from datetime import datetime, timezone
from typing import Optional

# ── Load .env ────────────────────────────────────────────────────────────
_env_path = os.path.join(os.path.expanduser("~"), ".hermes", ".env")
if os.path.isfile(_env_path):
    with open(_env_path) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())

# ── Model Config from config.yaml with full fallback chain ───────────────

def _get_models():
    cfg_path = os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml")
    if not os.path.isfile(cfg_path):
        return [("qwen/qwen3.6-plus:free", "https://openrouter.ai/api/v1", os.environ.get("OPENROUTER_API_KEY", ""))]
    with open(cfg_path) as f:
        cfg = yaml.safe_load(f)
    m = cfg.get("model", {})
    providers = []
    pk = os.environ.get(m.get("api_key_env", "OPENROUTER_API_KEY"), "")
    if pk:
        providers.append((m["default"], m.get("base_url", "https://openrouter.ai/api/v1"), pk))
    for fb in cfg.get("fallback_providers", []):
        key = os.environ.get(fb.get("api_key_env", ""), "")
        if key:
            providers.append((fb["model"], fb["base_url"], key))
    return providers

def _call_llm(prompt, system_prompt="", response_format=False, max_tokens=4000, temperature=0.2):
    # Qwen needs 'json' in prompt for json_object format
    if response_format and "json" not in prompt.lower():
        prompt = prompt + "\nRespond in JSON format."
    for model_id, base_url, api_key in _MODELS:
        try:
            payload = {"model": model_id, "messages": [], "max_tokens": max_tokens, "temperature": temperature}
            if system_prompt:
                payload["messages"].append({"role": "system", "content": system_prompt})
            payload["messages"].append({"role": "user", "content": prompt})
            if response_format:
                payload["response_format"] = {"type": "json_object"}
            req = urllib.request.Request(f"{base_url}/chat/completions", data=json.dumps(payload).encode(),
                                         headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode())
            return result["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            body = ""
            try: body = e.read().decode()[:100]
            except: pass
            if e.code in (400, 401): continue
            print(f"  HTTP {e.code} on {model_id}, trying next... {body[:60]}")
            time.sleep(5)
        except Exception as e:
            print(f"  {model_id}: {str(e)[:80]}")
            time.sleep(2)
    return None

_MODELS = _get_models()

# ── Paths ────────────────────────────────────────────────────────────────
PLAN_FILE = os.path.join(os.path.expanduser("~"), ".hermes", "rss_plans", "improvement_plan.json")
AGENT_DIR = os.path.join(os.path.expanduser("~"), ".hermes", "hermes-agent-self-evolution")
TOOLS_DIR = os.path.join(os.path.expanduser("~"), ".hermes", "tools")
LOG_DIR = os.path.join(os.path.expanduser("~"), ".hermes", "rss_plans", "exec_logs")

CODEBASE_STRUCTURE = """
~/.hermes/hermes-agent-self-evolution/
  evolution/core/  - config.py, constraints.py, dataset_builder.py, external_importers.py, fitness.py
  evolution/skills/ - evolve_skill.py, skill_module.py
  evolution/tools/  - tool implementations
  evolution/prompts/ - prompt templates
  evolution/monitor/ - observability
  evolution/code/   - code evolution
~/.hermes/tools/    - Hermes tool implementations
~/.hermes/skills/   - Skill files
"""

AGENT_CONTEXT = """Hermes Agent is a CLI-based AI agent on Linux with Telegram gateway.
Key: tools/ (implementations), evolution/ (self-improvement), skills/ (procedural memory),
cron jobs, browser automation, compressed vector memory, multi-agent delegation, RL training.
Codebase: ~/.hermes/hermes-agent-self-evolution/ and ~/.hermes/"""

# ── Plan Management ──────────────────────────────────────────────────────

def load_plan():
    if not os.path.exists(PLAN_FILE):
        print(f"  No improvement plan at {PLAN_FILE}")
        return None
    with open(PLAN_FILE) as f:
        return json.load(f)

def save_plan(plan):
    with open(PLAN_FILE, "w") as f:
        json.dump(plan, f, indent=2)

def get_next_pending_item(plan):
    for item in plan.get("plan", []):
        if item.get("status") == "pending":
            return item
    return None

def mark_item_completed(item, plan, result=""):
    for pi in plan.get("plan", []):
        if pi.get("rank") == item.get("rank"):
            pi["status"] = "completed"
            pi["completed_at"] = datetime.now(timezone.utc).isoformat()
            pi["result"] = result[:500]
            break
    save_plan(plan)

def mark_item_failed(item, plan, error):
    for pi in plan.get("plan", []):
        if pi.get("rank") == item.get("rank"):
            pi["status"] = "failed"
            pi["error"] = error[:500]
            pi["failed_at"] = datetime.now(timezone.utc).isoformat()
            break
    save_plan(plan)

# ── Code Generation ──────────────────────────────────────────────────────

def gather_context(target_files):
    context = ""
    for filepath in target_files:
        if filepath.startswith("~"):
            filepath = os.path.expanduser(filepath)
        if filepath.startswith("/"):
            possible = [filepath]
        elif "tools/" in filepath:
            possible = [os.path.join(TOOLS_DIR, filepath.split("/")[-1]), filepath]
        elif "skills/" in filepath:
            possible = [os.path.join(os.path.expanduser("~"), ".hermes", "skills", filepath.split("/")[-1]), filepath]
        else:
            possible = [os.path.join(AGENT_DIR, filepath), filepath]
        for p in possible:
            if os.path.isfile(p):
                try:
                    with open(p) as f:
                        content = f.read()[:2000]
                    context += f"\n--- FILE: {p} ---\n{content}"
                    break
                except:
                    continue
    return context if context else " (files not found - create new)"

def generate_improvement_code(item, file_context):
    prompt = f"""You are an expert Python developer improving an AI agent codebase.

TASK: Implement this improvement for Hermes Agent:
Title: {item.get('title', '')}
Description: {item.get('description', '')}
Source: {item.get('source_article', '')}
Impact: {item.get('impact', '?')} | Complexity: {item.get('estimated_complexity', '?')}

Codebase structure:
{CODEBASE_STRUCTURE}
"""
    target_files = item.get("target_files", [])
    if target_files:
        prompt += f"Target files: {', '.join(target_files)}\n"
    if file_context:
        prompt += f"\nCurrent file contents:\n{file_context[:3000]}\n"

    prompt += f"""
Generate the code to implement this improvement.

Respond ONLY with JSON:
{{"files": [{{"path": "relative_or_absolute_path","action": "create|modify","content": "complete file content","description": "what it does"}}],
"explanation": "brief explanation","follow_up_steps": []}}

RULES: Valid Python only. No placeholders (# TODO/pass). Include imports, type hints, docstrings.
If new tool -> ~/.hermes/tools/xxx_tool.py. If modifying -> show COMPLETE new file.
Keep focused on this single improvement."""

    for attempt in range(5):
        content = _call_llm(prompt, response_format=True, max_tokens=5000, temperature=0.2)
        if content:
            try:
                result = json.loads(content)
                if "files" in result:
                    print(f"  Code generated on attempt {attempt+1}")
                    return result
            except json.JSONDecodeError:
                pass
            print(f"  Attempt {attempt+1}: invalid JSON, retrying...")
            prompt += "\n\nPrevious response was invalid JSON. Try again with EXACTLY the format requested."
            time.sleep(5)
        else:
            wait = 15 * (attempt + 1)
            print(f"  Attempt {attempt+1} failed, waiting {wait}s...")
            time.sleep(wait)

    print(f"  Code generation failed after 5 attempts")
    return None

# ── Code Application ─────────────────────────────────────────────────────

def apply_files(files, item):
    changes = []
    os.makedirs(LOG_DIR, exist_ok=True)
    for fs in files:
        path = fs.get("path", "")
        content = fs.get("content", "")
        action = fs.get("action", "create")
        if not path or not content:
            continue

        if path.startswith("/"): full_path = path
        elif path.startswith("~"): full_path = os.path.expanduser(path)
        elif "tools/" in path or path.endswith("_tool.py"): full_path = os.path.join(TOOLS_DIR, path.split("/")[-1])
        elif "skills/" in path: full_path = os.path.join(os.path.expanduser("~"), ".hermes", "skills", path.split("/")[-1])
        else: full_path = os.path.join(AGENT_DIR, path)

        if full_path:
            try:
                if os.path.exists(full_path) and action == "modify":
                    backup = full_path + f".backup.{datetime.now().strftime('%Y%m%d%H%M%S')}"
                    subprocess.run(["cp", full_path, backup], check=True, timeout=10, capture_output=True)
                    changes.append(f"  Backed up: {full_path}")
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "w") as f: f.write(content)
                changes.append(f"  {action.upper()}: {full_path} ({len(content)} bytes)")
            except Exception as e:
                changes.append(f"  ERROR writing {full_path}: {e}")
    return changes

def validate_python(filepath):
    try:
        r = subprocess.run(["python3", "-m", "py_compile", filepath], capture_output=True, text=True, timeout=10)
        return r.returncode == 0, r.stderr.strip()
    except Exception as e:
        return False, str(e)

# ── Git Commit ───────────────────────────────────────────────────────────

def git_commit(message):
    if not os.path.exists(os.path.join(AGENT_DIR, ".git")):
        return "No git repo in agent dir"
    subprocess.run(["git", "add", "-A"], cwd=AGENT_DIR, capture_output=True, timeout=10)
    r = subprocess.run(["git", "commit", "-m", message], cwd=AGENT_DIR, capture_output=True, text=True, timeout=10)
    return r.stdout.strip() or r.stderr.strip()[:200]

# ── Main ─────────────────────────────────────────────────────────────────

def process_item(item, plan):
    """Process a single improvement item. Returns summary dict."""
    print(f"  --- Item #{item.get('rank', '?')}: {item.get('title', '')[:70]} ---")
    print(f"  Impact: {item.get('impact', '?')} | Complexity: {item.get('estimated_complexity', '?')}")
    print(f"  Source: {item.get('source_article', '')[:80]}")

    # Generate code with retries
    file_context = gather_context(item.get("target_files", []))
    code = None
    for attempt in range(3):
        code = generate_improvement_code(item, file_context)
        if code:
            break
        print(f"  Retry {attempt+1}...")
        time.sleep(10)

    if not code or "files" not in code:
        mark_item_failed(item, plan, "Code generation failed after retries")
        return {"rank": item.get("rank"), "title": item.get("title"), "status": "failed", "reason": "generation_failed"}

    print(f"  Generated {len(code['files'])} file(s)")
    if code.get("explanation"):
        print(f"  Explanation: {code['explanation'][:200]}")

    # Apply changes
    item["status"] = "in_progress"
    save_plan(plan)
    changes = apply_files(code["files"], item)
    for c in changes:
        print(f"    {c}")

    # Validate
    errors = []
    for fs in code["files"]:
        if fs.get("path", "").endswith(".py"):
            p = fs["path"]
            if p.startswith("~"): p = os.path.expanduser(p)
            if not p.startswith("/"):
                if "tools/" in p: p = os.path.join(TOOLS_DIR, p.split("/")[-1])
                else: p = os.path.join(AGENT_DIR, p)
            if os.path.exists(p):
                ok, err = validate_python(p)
                if not ok:
                    errors.append(f"SYNTAX error in {p}: {err[:150]}")

    if errors:
        for e in errors:
            print(f"    {e}")
        mark_item_failed(item, plan, "\n".join(errors))
        return {"rank": item.get("rank"), "title": item.get("title"), "status": "failed", "reason": "validation_errors"}
    else:
        gc = git_commit(f"rss-improve: {item.get('title', '')}")
        print(f"  Git: {gc[:120]}")
        result = f"Applied {len(code['files'])} file(s)"
        mark_item_completed(item, plan, result)
        return {"rank": item.get("rank"), "title": item.get("title"), "status": "completed", "files": len(code["files"])}


def main():
    START_TIME = time.time()
    MAX_DURATION = 55 * 60  # Process for max 55 minutes, leave 5 min buffer

    print("=" * 70)
    print("Hermes Self-Improvement Executor - Multi-Item Run")
    print("=" * 70)
    print(f"Start: {datetime.now(timezone.utc).isoformat()}")
    print(f"Time budget: {MAX_DURATION // 60} minutes")
    print(f"Active model providers: {len(_MODELS)}")
    print()

    print("[1/2] Loading improvement plan...")
    plan = load_plan()
    if plan is None:
        print("  No plan available. Run RSS Planner first.")
        return json.dumps({"status": "no_plan"})

    items = plan.get("plan", [])
    pending = [i for i in items if i.get("status") == "pending"]
    completed = [i for i in items if i.get("status") == "completed"]
    failed_items = [i for i in items if i.get("status") == "failed"]
    print(f"  Plan: {plan.get('generated_at', '?')}")
    print(f"  Total: {len(items)} | Pending: {len(pending)} | Completed: {len(completed)} | Failed: {len(failed_items)}")
    print()

    if not pending:
        print("  All items done. Run RSS Planner to generate a new plan.")
        return json.dumps({"status": "all_done"})

    results = []
    items_processed = 0

    for item in pending:
        elapsed = time.time() - START_TIME
        remaining = MAX_DURATION - elapsed
        remaining_pct = (remaining / MAX_DURATION) * 100

        print(f"\n[Item {items_processed + 1}] Time remaining: {remaining/60:.1f}m ({remaining_pct:.0f}%)")
        print(f"[2/3] Processing...")

        # Estimate if we have time (complexity-based)
        complexity = item.get("estimated_complexity", "moderate")
        est_time = {"quick": 3*60, "moderate": 6*60, "substantial": 10*60}.get(complexity, 6*60)

        if remaining < est_time * 0.6:
            print(f"  Not enough time remaining (est {est_time//60}m needed, {remaining//60}m left). Stopping.")
            break

        item_start = time.time()
        result = process_item(item, plan)
        item_duration = time.time() - item_start
        results.append(result)
        items_processed += 1
        print(f"  Completed in {item_duration/60:.1f}m")

        # Small break between items
        time.sleep(5)

    # Summary
    total_time = time.time() - START_TIME
    completed_count = sum(1 for r in results if r.get("status") == "completed")
    failed_count = sum(1 for r in results if r.get("status") == "failed")

    print()
    print("=" * 70)
    print(f"SUMMARY - {items_processed} items processed in {total_time/60:.1f}m")
    print(f"  Completed: {completed_count}")
    print(f"  Failed: {failed_count}")
    print(f"  Still pending: {len(pending) - items_processed}")
    for r in results:
        status_icon = "✓" if r["status"] == "completed" else "✗"
        print(f"  {status_icon} #{r['rank']}: {r['title'][:60]}")
    print("=" * 70)

    return json.dumps({
        "status": "completed_batch",
        "processed": items_processed,
        "completed": completed_count,
        "failed": failed_count,
        "total_time_seconds": total_time,
        "results": results,
    })

if __name__ == "__main__":
    main()
