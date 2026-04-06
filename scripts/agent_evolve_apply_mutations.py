#!/usr/bin/env python3
"""Apply mutations from evolution output - produces SPECIFIC patch instructions.

This script reads the evolution pipeline output AND the actual skill files,
then diagnoses EXACTLY what needs to change with before/after values.
"""

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any

SCRIPT_DIR = Path(os.path.abspath(os.path.dirname(__file__)))
ROOT_DIR = SCRIPT_DIR.parent
EVOLUTION_DIR = ROOT_DIR / "evolution"
STATE_DB = Path(os.path.expanduser("~/.hermes/state.db"))
HERMES_HOME = Path(os.path.expanduser("~/.hermes"))
CRON_DIR = HERMES_HOME / "cron"
MUTATION_TARGETS_FILE = EVOLUTION_DIR / "mutation_targets.json"
SKILLS_ROOT = Path(os.path.expanduser("~/.hermes/skills"))
WORKSPACE_SKILLS = Path(os.path.expanduser("~/.hermes/workspace/skills"))


def load_error_patterns() -> dict:
    """Load top error patterns from state.db messages table."""
    try:
        import sqlite3
        conn = sqlite3.connect(str(STATE_DB))
        # Only match content that clearly indicates tool errors, not successes
        cur = conn.execute("""
            SELECT CASE
                WHEN content LIKE '%Traceback%' OR content LIKE '%stderr%' THEN 'python_traceback'
                WHEN content LIKE '%exit_code": -1%' AND content LIKE '%Security%' THEN 'security_scan_denied'
                WHEN content LIKE '%exit_code": -1%' AND content LIKE '%BLOCKED%User denied%' THEN 'user_blocked'
                WHEN content LIKE '%exit_code": -1%' AND content LIKE '%asking the user%approval%' THEN 'approval_required'
                WHEN content LIKE '%exit_code": -1%' AND content LIKE '%script execution via -e/-c%' THEN 'inline_script_denied'
                WHEN content LIKE '"status": "timeout"' THEN 'tool_timeout'
                WHEN content LIKE '%Could not find a match for old_string%' THEN 'patch_no_match'
                WHEN content LIKE '%Failed to write file%' THEN 'write_file_failed'
                WHEN content LIKE '%Memory is not available%' THEN 'memory_disabled'
                WHEN content LIKE '%command not found%' OR content LIKE '%FileNotFound%' THEN 'command_not_found'
                WHEN content LIKE '%Browserbase session%' THEN 'browser_session_failed'
                WHEN content LIKE '%Found 2 matches for old_string%' THEN 'patch_ambiguous_match'
                WHEN content LIKE '%execution interrupted%' AND content LIKE '%user sent a new message%' THEN 'user_interrupted'
                WHEN content LIKE '%page.goto: Timeout%' OR content LIKE '%page.goto%' THEN 'browser_timeout'
                WHEN content LIKE '%exited due to error%' THEN 'process_exited_error'
                WHEN content LIKE '%exit_code": -1%' AND content LIKE '%timed out%' THEN 'command_timed_out'
                ELSE ''
            END as error_type,
            COUNT(*) as cnt
            FROM messages
            WHERE role = 'tool'
              AND (
                (content LIKE '%exit_code": -1%')
                OR (content LIKE '"status": "timeout"')
                OR (content LIKE '%Traceback%')
                OR (content LIKE '%stderr%')
                OR (content LIKE '%execution interrupted%' AND content LIKE '%user sent a new message%')
                OR (content LIKE '%page.goto: Timeout%')
                OR (content LIKE '%exited due to error%')
                OR (content LIKE '%exit_code": -1%' AND content LIKE '%timed out%')
              )
            GROUP BY error_type
            ORDER BY cnt DESC
        """)
        patterns = {row[0]: row[1] for row in cur.fetchall() if row[0]}
        conn.close()
        return patterns
    except Exception:
        return {}


def load_loop_patterns() -> dict:
    """Identify loop-prone error patterns from state.db."""
    try:
        import sqlite3
        conn = sqlite3.connect(str(STATE_DB))
        # Find tools that are called excessively in long sessions (loop indicator)
        cur = conn.execute("""
            SELECT tool_name, COUNT(*) as cnt
            FROM messages
            WHERE role = 'tool'
              AND tool_name IS NOT NULL
            GROUP BY tool_name
            ORDER BY cnt DESC
            LIMIT 10
        """)
        patterns = {row[0]: row[1] for row in cur.fetchall() if row[0]}
        conn.close()
        return patterns
    except Exception:
        return {}


def build_substantive_fix_targets(errors: int, timeouts: int, loops: int, cycle: int) -> list:
    """Generate SUBSTANTIVE mutation targets based on real error/timeout/loop data.
    
    Returns list of targets with specific content-level fix instructions.
    """
    targets = []
    
    error_patterns = load_error_patterns()
    loop_patterns = load_loop_patterns()
    
    # --- FIX: Top error pattern handling ---
    top_errors = sorted(error_patterns.items(), key=lambda x: -x[1])[:5]
    if top_errors and top_errors[0][1] >= 3:
        error_msg = top_errors[0][0][:100]
        error_count = top_errors[0][1]
        
        targets.append({
            "skill": "session-efficiency-guard",
            "type": "substantive_fix",
            "priority": "high",
            "reason": f"Error pattern '{error_msg}' appeared {error_count} times across sessions",
            "instruction": f"""Read session-efficiency-guard/SKILL.md and add a new error prevention rule.
The most frequent error is: {error_msg} ({error_count} occurrences)

What to do:
1. Add a new section called "## Error Prevention: {error_msg[:40]}" to the SKILL.md
2. Explain what causes this error and how to avoid it
3. Include a concrete code example or command pattern that prevents it
4. If this is a tool-specific error, add it to the tool-specific prevention list
5. Update the version number
6. Sync to workspace after patching
7. Verify: python3 scripts/run.py compile""",
            "file_paths": {
                "primary": str(SKILLS_ROOT / "session-efficiency-guard" / "SKILL.md"),
                "workspace": str(WORKSPACE_SKILLS / "session-efficiency-guard" / "SKILL.md"),
            },
        })
    
    # --- FIX: Timeout reduction ---
    if timeouts > 100:
        targets.append({
            "skill": "timeout-and-loop-detection",
            "type": "substantive_fix",
            "priority": "high",
            "reason": f"{timeouts} timeouts across sessions — need prescriptive timeout enforcement rules",
            "instruction": f"""Read timeout-and-loop-detection/SKILL.md and add PRESCRIPTIVE (not descriptive) timeout rules.
Current timeout count: {timeouts} across sessions (cycle {cycle})

What to do:
1. Add a new section "## Must-Do Timeout Rules (enforced)" 
2. List specific skills/tools that MUST have timeout= parameter
3. For each tool (terminal, process, browser), add the exact default timeout to use
4. Add a "before/after" code example showing a broken call vs a correct call
5. Reference which skills teach these tools and suggest patches to them
6. Update version number and sync to workspace
7. Verify: python3 scripts/run.py compile""",
            "file_paths": {
                "primary": str(SKILLS_ROOT / "timeout-and-loop-detection" / "SKILL.md"),
                "workspace": str(WORKSPACE_SKILLS / "timeout-and-loop-detection" / "SKILL.md"),
            },
        })
    
    # --- FIX: Loop pattern handling ---
    top_loops = sorted(loop_patterns.items(), key=lambda x: -x[1])[:5]
    if top_loops and loops > 20:
        loop_tool = top_loops[0][0]
        loop_count = top_loops[0][1]
        targets.append({
            "skill": "session-efficiency-guard",
            "type": "substantive_fix",
            "priority": "medium",
            "reason": f"Tool '{loop_tool}' called {loop_count} times in large sessions — possible loop indicator",
            "instruction": f"""Read session-efficiency-guard/SKILL.md and add loop detection for '{loop_tool}'.
Evidence: {loop_tool} was called {loop_count} times across sessions with >30 events.

What to do:
1. Add a "## Tool Call Frequency Guard" section
2. Define max reasonable call counts per tool per session
3. Add early-exit rules: "If tool X called >N times without progress, stop and reassess"
4. Include a checklist: "Am I in a loop? Check: 1) Same tool >N calls 2) Same error 3) No state change"
5. Update version number
6. Verify: python3 scripts/run.py compile""",
            "file_paths": {
                "primary": str(SKILLS_ROOT / "session-efficiency-guard" / "SKILL.md"),
                "workspace": str(WORKSPACE_SKILLS / "session-efficiency-guard" / "SKILL.md"),
            },
        })
    
    # --- FIX: Stagnation escape ---
    stag_file = EVOLUTION_DIR / "stagnation.json"
    if stag_file.exists():
        try:
            stag = json.loads(stag_file.read_text())
            if stag.get("cycles_stagnant", 0) > 50:
                targets.append({
                    "skill": "agent-evolve",
                    "type": "substantive_fix",
                    "priority": "high",
                    "reason": f"Evolution plateaued for {stag['cycles_stagnant']} cycles — need structural change to mutation strategy",
                    "instruction": f"""The evolution pipeline has been plateaued at ~0.688 score for {stag.get('cycles_stagnant', '?')}+ cycles. 95.6% of mutations are rejected. The scoring formula ceiling and mutation types need investigation.

What to do:
1. Read the agent-evolve/SKILL.md convergence section
2. Add a "## Plateau Escape Strategy" section documenting:
   - Current acceptance rate problem (< 5% accepted)
   - Why cycle number updates don't improve scores
   - What types of mutations HAVE been accepted historically
   - New mutation types to try: scoring formula changes, tool coordination fixes, skill merges
3. Update the convergence strategy to require CONTENT changes, not tracking updates
4. Verify: python3 scripts/run.py compile""",
                    "file_paths": {
                        "primary": str(SKILLS_ROOT / "agent-evolve" / "SKILL.md"),
                    },
                })
        except (json.JSONDecodeError, KeyError):
            pass
    
    # --- FIX: Check consolidated_learnings for unacted items ---
    learnings_file = CRON_DIR / "consolidated_learnings.md"
    state_file = CRON_DIR / "improvement_state.json"
    if learnings_file.exists():
        learnings = learnings_file.read_text()
        if learnings.strip() and len(learnings) > 100:
            acted_items = set()
            if state_file.exists():
                try:
                    state = json.loads(state_file.read_text())
                    acted_items = set(state.get("acted_on", []))
                except (json.JSONDecodeError, KeyError):
                    pass
            
            # Parse learning items and find unacted ones
            unacted = []
            for line in learnings.split("\n"):
                line = line.strip()
                if line.startswith("- ") and line not in acted_items:
                    unacted.append(line)
            
            if unacted:
                targets.append({
                    "skill": "agent-evolve",
                    "type": "substantive_fix",
                    "priority": "high",
                    "reason": f"Unacted learning items from external repo review: {len(unacted)} items",
                    "instruction": f"""Consolidated learnings from external repo reviews contain {len(unacted)} unacted items.

Top unacted items:
{chr(10).join('  ' + item for item in unacted[:5])}

What to do:
1. Pick the top 1-2 items most relevant to HERMES agent
2. IMPLEMENT them as: new skills, patches to existing skills, or tool fixes
3. Be specific — create real code changes, not documentation
4. After implementing, update ~/.hermes/cron/improvement_state.json with an "acted_on" list
5. Verify: python3 scripts/run.py compile""",
                    "file_paths": {
                        "primary": str(SKILLS_ROOT / "agent-evolve" / "SKILL.md"),
                    },
                })
    
    return targets


def read_skill_content(skill_name: str) -> str:
    """Read a skill's SKILL.md, trying multiple locations."""
    locations = [
        SKILLS_ROOT / skill_name / "SKILL.md",
        SKILLS_ROOT / "agent-evolve" / "skills" / skill_name / "SKILL.md",
        WORKSPACE_SKILLS / skill_name / "SKILL.md",
    ]
    for loc in locations:
        if loc.exists():
            return loc.read_text()
    return ""


def extract_cycle_from_content(content: str) -> int:
    """Find the highest cycle number mentioned in content."""
    matches = re.findall(r'cycle\s+(\d+)', content, re.IGNORECASE)
    return max((int(m) for m in matches), default=0)


def build_specific_mutation_targets(result: dict) -> List[Dict[str, Any]]:
    """Build mutation targets with EXACT before/after values."""
    targets = []
    
    score = result.get("score", 0)
    errors = result.get("n_errors", 0) or result.get("total_errors", 0)
    timeouts = result.get("n_timeouts", 0) or result.get("total_timeouts", 0)
    loops = result.get("n_loops", 0) or result.get("looping_sessions", 0)
    skills = result.get("n_skills", 0) or result.get("skills_before", 0)
    cycle = result.get("cycle", 0)
    
    # Get convergence info
    convergence_cycles = 0
    stag_file = EVOLUTION_DIR / "stagnation.json"
    if stag_file.exists():
        try:
            stag = json.loads(stag_file.read_text())
            convergence_cycles = stag.get("cycles_stagnant", 0)
        except (json.JSONDecodeError, KeyError):
            pass
    
    # === TIMEOUT TARGET ===
    timeout_content = read_skill_content("timeout-and-loop-detection")
    if timeout_content and timeouts > 50:
        last_cycle = extract_cycle_from_content(timeout_content)
        
        severity = "high" if timeouts > 200 else "medium" if timeouts > 100 else "low"
        
        instruction = f"Read timeout-and-loop-detection/SKILL.md and apply these patches:\n"
        instruction += f"1. Update ALL cycle references from {last_cycle} to {cycle}\n"
        instruction += f"   Use patch: old_string='cycle {last_cycle}' → new_string='cycle {cycle}'\n"
        instruction += f"2. Update metrics section with:\n"
        instruction += f"   - {timeouts} timeouts across {skills} skills\n"
        instruction += f"3. Verify with: python3 scripts/run.py compile\n"
        
        targets.append({
            "skill": "timeout-and-loop-detection",
            "type": "update_cycle_metrics",
            "priority": severity,
            "reason": f"cycle refs at {last_cycle}, need {cycle}; {timeouts} timeouts, {skills} skills",
            "instruction": instruction,
            "file_paths": {
                "primary": str(SKILLS_ROOT / "timeout-and-loop-detection" / "SKILL.md"),
                "workspace": str(WORKSPACE_SKILLS / "timeout-and-loop-detection" / "SKILL.md"),
            },
        })
    
    # === ERROR TARGET ===
    eff_content = read_skill_content("session-efficiency-guard")
    if eff_content and errors > 30:
        last_cycle = extract_cycle_from_content(eff_content)
        
        instruction = f"Read session-efficiency-guard/SKILL.md and apply these patches:\n"
        instruction += f"1. Update ALL cycle references from {last_cycle} to {cycle}\n"
        instruction += f"   Use patch: old_string='cycle {last_cycle}' → new_string='cycle {cycle}'\n"
        instruction += f"2. Update error/timeout metrics with: {errors} errors, {timeouts} timeouts, {loops} loops\n"
        instruction += f"3. Sync to workspace: cp to {WORKSPACE_SKILLS}/session-efficiency-guard/\n"
        instruction += f"4. Verify with: python3 scripts/run.py compile\n"
        
        targets.append({
            "skill": "session-efficiency-guard",
            "type": "update_cycle_metrics",
            "priority": "high",
            "reason": f"cycle refs at {last_cycle}, need {cycle}; {errors} errors, {loops} loops",
            "instruction": instruction,
            "file_paths": {
                "primary": str(SKILLS_ROOT / "session-efficiency-guard" / "SKILL.md"),
                "workspace": str(WORKSPACE_SKILLS / "session-efficiency-guard" / "SKILL.md"),
            },
        })
    
    # === CONVERGENCE/SUBTRACTIVE TARGET ===
    if convergence_cycles > 50:
        targets.append({
            "skill": "agent-evolve",
            "type": "subtractive_cleanup",
            "priority": "medium",
            "reason": f"{convergence_cycles} cycles at same score — need subtractive mutations",
            "instruction": f"1. Find duplicate skills in ~/.hermes/skills/\n2. Run `python3 scripts/run.py distill`\n3. Remove or merge bloated skills\n4. Verify: python3 scripts/run.py compile\n",
            "file_paths": {"primary": str(SKILLS_ROOT / "agent-evolve" / "SKILL.md")},
        })
    
    # === TRACKING TARGET ===
    agenovle_content = read_skill_content("agent-evolve")
    last_cycle_in_skill = extract_cycle_from_content(agenovle_content)
    
    if last_cycle_in_skill == 0 or abs(last_cycle_in_skill - cycle) > 5:
        targets.append({
            "skill": "agent-evolve",
            "type": "update_tracking",
            "priority": "low",
            "reason": f"Tracking at cycle {last_cycle_in_skill}, needs update to {cycle}",
            "instruction": f"1. Read agent-evolve/SKILL.md convergence section\n2. Add cycle {cycle} data point: score={score:.4f}, errors={errors}, timeouts={timeouts}, loops={loops}\n3. Update all cycle references to {cycle}\n",
            "file_paths": {"primary": str(SKILLS_ROOT / "agent-evolve" / "SKILL.md")},
        })
    
    return targets


def main():
    """Run mutation diagnosis with specific patch instructions."""
    MUTATION_TARGETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    
    # Load evolution result from what run.py saved
    prompt_file = Path(os.path.expanduser("~/.hermes/cron/evolution_prompt.json"))
    result = {}
    
    if prompt_file.exists():
        try:
            prompt_data = json.loads(prompt_file.read_text())
            result = {
                "score": prompt_data.get("score", 0),
                "n_errors": prompt_data.get("errors", 0),
                "n_timeouts": prompt_data.get("timeouts", 0),
                "n_loops": prompt_data.get("loops", 0),
                "n_skills": prompt_data.get("skills", 0),
                "cycle": prompt_data.get("cycle", 0),
                "outcome": prompt_data.get("outcome", ""),
            }
        except (json.JSONDecodeError, KeyError):
            pass
    
    # Fallback to history
    if not result:
        history_file = EVOLUTION_DIR / "history.jsonl"
        if history_file.exists():
            try:
                lines = history_file.read_text().strip().split("\n")
                for line in reversed(lines):
                    if line.strip():
                        entry = json.loads(line)
                        result = {
                            "score": entry.get("score", 0),
                            "n_errors": entry.get("total_errors", 0),
                            "n_timeouts": entry.get("total_timeouts", 0),
                            "n_loops": entry.get("looping_sessions", 0),
                            "cycle": entry.get("cycle", 0),
                            "outcome": entry.get("outcome", ""),
                        }
                        break
            except (json.JSONDecodeError, KeyError):
                pass
    
    if not result:
        print("No evolution data. Run 'run.py evolve' first.")
        return []
    
    # Build substantive targets FIRST (real fixes from error/timeout/loop data)
    substantive_targets = build_substantive_fix_targets(
        errors=result.get("n_errors", 0) or result.get("total_errors", 0),
        timeouts=result.get("n_timeouts", 0) or result.get("total_timeouts", 0),
        loops=result.get("n_loops", 0) or result.get("looping_sessions", 0),
        cycle=result.get("cycle", 0),
    )
    
    # Build cosmetic tracking targets (secondary, low priority)
    cosmetic_targets = build_specific_mutation_targets(result)
    # Demote all cosmetic targets to cosmetic_tracking
    for t in cosmetic_targets:
        t["priority"] = "low"
        if t["type"] == "update_cycle_metrics":
            t["type"] = "cosmetic_tracking"
    
    # Substantive targets go first, cosmetic ones last
    targets = substantive_targets + cosmetic_targets
    
    MUTATION_TARGETS_FILE.write_text(json.dumps({
        "targets": targets,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "substantive_count": len(substantive_targets),
        "cosmetic_count": len(cosmetic_targets),
    }, indent=2))
    
    print(f"\n=== {len(targets)} Specific Mutation Targets ({len(substantive_targets)} substantive, {len(cosmetic_targets)} cosmetic) ===")
    for t in targets:
        pri = t["priority"].upper()
        tag = "[SUBSTANTIVE]" if t.get("type") == "substantive_fix" else "[TRACKING]"
        print(f"\n--- [{pri}] {tag} {t['skill']} ({t['type']}) ---")
        print(f"Reason: {t['reason']}")
        print(f"INSTRUCTIONS:")
        print(t['instruction'])
    
    print(f"\n=== LLM Agent MUST Apply Patches ===")
    print(f"FOR EACH HIGH or MEDIUM SUBSTANTIVE target:")
    print(f"1. read_file(path='<file_path>') to read current content")
    print(f"2. patch(path='<file_path>', mode='replace', old_string='<exact text>', new_string='<improved text>')")
    print(f"3. After patching, sync: cp <primary> <workspace_path>")
    print(f"4. Verify: cd ~/.hermes/skills/agent-evolve && python3 scripts/run.py compile")
    print(f"\nCRITICAL: Apply at least ONE substantive fix. Pure cycle number updates do NOT count.")
    print(f"Cosmetic tracking targets (cycle numbers) should only be applied AFTER substantive work is done.")
    print(f"NO SUBSTANTIVE PATCHES APPLIED = SESSION FAILURE.")
    
    return targets


if __name__ == "__main__":
    targets = main()
    sys.exit(0 if targets else 1)
