"""RSS Improvement Planner - Daily scan of AI/ML research feeds.

Fetches all configured RSS/Atom feeds, extracts article summaries,
scores them for relevance to Hermes agent improvement via LLM-as-judge,
and writes a ranked improvement plan to disk.

Uses config.yaml model + all 20 fallback providers for reliability.
"""

import json
import os
import re
import time
import urllib.request
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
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
    """Build ordered list of (model, base_url, api_key) from config.yaml."""
    import yaml
    cfg_path = os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml")
    if not os.path.isfile(cfg_path):
        return []
    with open(cfg_path) as f:
        cfg = yaml.safe_load(f)

    m = cfg.get("model", {})
    primary_model = m.get("default", "")
    primary_base = m.get("base_url", "https://openrouter.ai/api/v1")
    primary_key_env = m.get("api_key_env", "OPENROUTER_API_KEY")
    primary_key = os.environ.get(primary_key_env, "")

    providers = []
    if primary_key:
        providers.append((primary_model, primary_base, primary_key, primary_key_env))

    for fb in cfg.get("fallback_providers", []):
        key = os.environ.get(fb.get("api_key_env", ""), "")
        if key:
            providers.append((fb["model"], fb["base_url"], key, fb["api_key_env"]))

    return providers

def _call_llm(prompt, system_prompt="", response_format=False, max_tokens=4000, temperature=0.1):
    """Call LLM with full fallback chain. Returns content string or None."""
    # Qwen models require 'json' in the prompt when response_format=json_object
    if response_format and "json" not in prompt.lower():
        prompt = prompt + "\nRespond in JSON format."
    for model_id, base_url, api_key, key_env in MODELS:
        try:
            payload = {
                "model": model_id,
                "messages": [],
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if system_prompt:
                payload["messages"].append({"role": "system", "content": system_prompt})
            payload["messages"].append({"role": "user", "content": prompt})
            if response_format:
                payload["response_format"] = {"type": "json_object"}

            url = f"{base_url}/chat/completions"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode())
            return result["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode()[:120]
            except Exception:
                pass
            if e.code in (400, 401):
                continue  # bad key/model, skip provider
            print(f"  HTTP {e.code} on {model_id} ({key_env}), trying next... {body[:80]}")
            time.sleep(5)
        except Exception as e:
            print(f"  {model_id} ({key_env}) failed: {str(e)[:80]}")
            time.sleep(2)
    print(f"  WARNING: All {len(MODELS)} model providers failed")
    return None

MODELS = _get_models()
ACTIVE_PROVIDERS = len(MODELS)
if MODELS:
    print(f"Loaded {ACTIVE_PROVIDERS} model providers from config.yaml")
    for mid, _, _, ke in MODELS:
        print(f"  - {mid} ({ke})")

# ── RSS Feeds (only ones that actually responded) ────────────────────────

FEEDS = [
    {"name": "Hugging Face Blog", "url": "https://huggingface.co/blog/feed.xml"},
    {"name": "Google Research Blog", "url": "https://research.google/blog/rss"},
    {"name": "DeepMind Blog", "url": "https://deepmind.com/blog/feed/basic"},
    {"name": "arXiv cs.LG", "url": "https://arxiv.org/rss/cs.LG"},
    {"name": "arXiv cs.CL", "url": "https://arxiv.org/rss/cs.CL"},
    {"name": "arXiv cs.CV", "url": "https://arxiv.org/rss/cs.CV"},
    {"name": "arXiv cs.AI", "url": "https://rss.arxiv.org/rss/cs.AI"},
    {"name": "arXiv stat.ML", "url": "https://arxiv.org/rss/stat.ML"},
    {"name": "NVIDIA Technical Blog", "url": "https://developer.nvidia.com/blog/feed"},
    {"name": "EleutherAI Blog", "url": "https://blog.eleuther.ai/index.xml"},
    {"name": "Microsoft Research", "url": "https://www.microsoft.com/en-us/research/feed/"},
    {"name": "Replicate Blog", "url": "https://replicate.com/blog/rss"},
    {"name": "Explosion", "url": "https://explosion.ai/feed"},
    {"name": "fast.ai", "url": "https://www.fast.ai/index.xml"},
    {"name": "Stanford CRFM", "url": "https://crfm.stanford.edu/feed"},
    {"name": "Lightning AI", "url": "https://lightning.ai/pages/feed/"},
    {"name": "Paperspace Blog", "url": "https://blog.paperspace.com/rss/"},
    {"name": "DagsHub Blog", "url": "https://dagshub.com/blog/rss/"},
    {"name": "Wolfram Blog", "url": "https://blog.wolfram.com/feed/"},
    {"name": "Product Hunt", "url": "https://www.producthunt.com/feed"},
]

PLAN_DIR = os.path.join(os.path.expanduser("~"), ".hermes", "rss_plans")
PLAN_FILE = os.path.join(PLAN_DIR, "improvement_plan.json")
FEEDS_CACHE = os.path.join(PLAN_DIR, "articles_cache.json")

# Removed: Stability AI, Stanford HAI, Cohere, W&B, AssemblyAI, neptune.ai, Together AI
# (all consistently failed to respond with valid RSS/Atom XML)

AGENT_CONTEXT = """Hermes Agent is a CLI-based AI agent on Linux with Telegram gateway.
Key: tools/ (implementations), evolution/ (self-improvement), skills/ (procedural memory),
cron jobs, browser automation, compressed vector memory, multi-agent delegation, RL training.
Codebase: ~/.hermes/hermes-agent-self-evolution/ and ~/.hermes/"""


# ── Feed Fetching ────────────────────────────────────────────────────────

def strip_html(text):
    return re.sub(r'<[^>]+>', ' ', text).strip()


def fetch_feed(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Hermes-RSS/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        return {"error": str(e)[:100], "articles": 0}

    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        cleaned = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', raw)
        cleaned = re.sub(r'&(?!(amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)', '&amp;', cleaned)
        try:
            root = ET.fromstring(cleaned)
        except ET.ParseError:
            return {"error": "XML parse error", "articles": 0}

    # Atom
    if root.tag.endswith("}feed") or root.tag == "feed":
        ns = ""
        if "}" in root.tag:
            ns = root.tag.split("}")[0] + "}"
        articles = []
        for entry in root.findall(f"{ns}entry"):
            t = entry.find(f"{ns}title")
            s = entry.find(f"{ns}summary")
            c = entry.find(f"{ns}content")
            l = entry.find(f"{ns}link")
            summary = c.text or s.text or ""
            summary = strip_html(summary) if summary else ""
            articles.append({
                "title": t.text.strip() if t is not None and t.text else "",
                "summary": summary[:500],
                "link": l.get("href", "") if l is not None else "",
                "published": entry.find(f"{ns}published").text if entry.find(f"{ns}published") is not None and entry.find(f"{ns}published").text else "",
            })
        return {"articles": len(articles), "items": articles}

    # RSS 2.0
    channel = root.find("channel")
    if channel is None:
        return {"error": "No channel found", "articles": 0}
    articles = []
    for item in channel.findall("item"):
        t = item.find("title")
        d = item.find("description")
        l = item.find("link")
        desc = d.text or "" if d is not None else ""
        desc = strip_html(desc) if desc else ""
        articles.append({
            "title": t.text.strip() if t is not None and t.text else "",
            "summary": desc[:500],
            "link": l.text or "" if l is not None else "",
            "published": "",
        })
    return {"articles": len(articles), "items": articles}


def fetch_all_feeds():
    all_articles = []
    results = {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    max_per_feed = 5

    for feed in FEEDS:
        result = fetch_feed(feed["url"])
        results[feed["name"]] = result
        if result and "items" in result:
            for item in result["items"][:max_per_feed]:
                item["feed"] = feed["name"]
                pub = item.get("published", "")
                if pub:
                    try:
                        dt = None
                        for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
                            try:
                                dt = datetime.strptime(pub, fmt)
                                break
                            except ValueError:
                                continue
                        if dt and dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        if dt and dt < cutoff:
                            continue
                    except Exception:
                        pass
                all_articles.append(item)

    return all_articles, results


# ── Batch Scoring ────────────────────────────────────────────────────────

def batch_score_articles(articles):
    if not articles:
        return []
    BATCH_SIZE = 12
    scored = []
    for batch_start in range(0, len(articles), BATCH_SIZE):
        batch = articles[batch_start:batch_start + BATCH_SIZE]
        articles_text = "\n".join([
            f"{i+1}. [{a.get('feed', '')}] {a.get('title', '')[:120]}"
            for i, a in enumerate(batch)
        ])
        prompt = f"""Score these AI/ML articles 0-10 for improving Hermes Agent (CLI AI agent with tools/evolution/skills/memory/multi-agent/RL at ~/.hermes/).

Articles:
{articles_text}

Consider: agent architecture, new capabilities, ML techniques, infra patterns, evaluation, multi-agent.

Respond JSON array ONLY:
[{{"index":1..N,"score":0-10,"reason":"<10 words>","improvement_idea":"<specific change if>5>"}}]"""

        content = _call_llm(prompt, response_format=True, max_tokens=3000)
        if content:
            try:
                results = json.loads(content)
                for r in (results if isinstance(results, list) else []):
                    idx = r.get("index", 0) - 1
                    if 0 <= idx < len(batch):
                        scored.append({
                            **batch[idx],
                            "score": r.get("score", 0),
                            "reason": r.get("reason", ""),
                            "improvement_idea": r.get("improvement_idea", ""),
                        })
                high = [r for r in (results if isinstance(results, list) else []) if isinstance(r, dict) and r.get("score", 0) > 5]
                print(f"  Batch {batch_start//BATCH_SIZE+1}: {len(results) if isinstance(results, list) else 0} scored, {len(high)} high-relevance")
            except json.JSONDecodeError:
                print(f"  Batch {batch_start//BATCH_SIZE+1}: JSON parse failed")
        else:
            print(f"  Batch {batch_start//BATCH_SIZE+1}: no response")
        time.sleep(3)

    return scored


# ── Plan Generation ──────────────────────────────────────────────────────

def generate_improvement_plan(scored_articles):
    relevant = [a for a in scored_articles if isinstance(a.get("score"), (int, float)) and a.get("score", 0) > 3]
    relevant.sort(key=lambda x: x.get("score", 0), reverse=True)

    if not relevant:
        return {"generated_at": datetime.now(timezone.utc).isoformat(), "status": "no_actionable_insights",
                "total_articles_scanned": len(scored_articles), "items": []}

    top = relevant[:15]
    articles_summary = "\n\n".join([
        f"[{a['score']}/10] {a.get('feed', '')}: {a.get('title', '')}\n"
        f"  Idea: {a.get('improvement_idea', a.get('reason', ''))}"
        for a in top
    ])

    prompt = f"""You are an AI agent architect. Create a concrete ranked improvement plan for Hermes.

{AGENT_CONTEXT}

Research findings:
{articles_summary}

Create a prioritized list of specific, actionable codebase improvements.

Respond ONLY with:
{{"plan": [
  {{"rank":1,"title":"short title","description":"specific what to implement","source_article":"article title","source_url":"link","impact":"high/medium/low","estimated_complexity":"quick/moderate/substantial","target_files":["which files"],"status":"pending"}}
]}}"""

    content = _call_llm(prompt, response_format=True, max_tokens=4000, temperature=0.2)
    if content:
        try:
            plan_data = json.loads(content)
            return {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "status": "plan_generated",
                "total_articles_scanned": len(scored_articles),
                "relevant_articles": len(relevant),
                "source_articles": [{"title": a.get("title"), "feed": a.get("feed"), "url": a.get("link"), "score": a.get("score")} for a in top],
                **plan_data,
            }
        except json.JSONDecodeError:
            pass

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "plan_fallback",
        "total_articles_scanned": len(scored_articles),
        "relevant_articles": len(relevant),
        "plan": [{"rank": i+1, "title": a.get("title", "")[:80], "description": a.get("improvement_idea", a.get("reason", "")),
                  "source_article": a.get("title", ""), "source_url": a.get("link", ""),
                  "impact": "high" if a.get("score", 0) > 7 else "medium", "estimated_complexity": "moderate",
                  "target_files": [], "status": "pending"} for i, a in enumerate(relevant[:20])],
    }


# ── Main ─────────────────────────────────────────────────────────────────

def main():
    print("=" * 70)
    print("RSS Improvement Planner - Scanning AI/ML research feeds")
    print("=" * 70)
    print(f"Time: {datetime.now(timezone.utc).isoformat()}")
    print(f"Feeds: {len(FEEDS)} (verified responding) | Model providers: {ACTIVE_PROVIDERS}")
    print()

    os.makedirs(PLAN_DIR, exist_ok=True)

    print("[1/3] Fetching RSS/Atom feeds...")
    articles, feed_results = fetch_all_feeds()
    total_fetched = sum(r.get("articles", 0) for r in feed_results.values() if isinstance(r, dict))
    errors = {k: v for k, v in feed_results.items() if isinstance(v, dict) and "error" in v}
    print(f"  Fetched {total_fetched} articles from {len(FEEDS)} feeds")
    if errors:
        print(f"  FEED ERRORS: {', '.join(errors)}")
    print(f"  Articles to score: {len(articles)}")
    print()

    cache = {"cached_at": datetime.now(timezone.utc).isoformat(),
             "feed_results": {k: v for k, v in feed_results.items() if isinstance(v, dict) and "items" in v},
             "article_count": len(articles)}
    with open(FEEDS_CACHE, "w") as f:
        json.dump(cache, f, indent=2)

    if not articles:
        return json.dumps({"status": "no_articles"})

    print("[2/3] Scoring articles (batch, multi-provider)...")
    scored = batch_score_articles(articles)
    high = [a for a in scored if isinstance(a.get("score"), (int, float)) and a.get("score", 0) > 5]
    print(f"  Scored {len(scored)} articles, {len(high)} high-relevance")
    if high:
        print("  Top:")
        for a in sorted(high, key=lambda x: x.get("score", 0), reverse=True)[:5]:
            print(f"    [{a['score']}/10] {a.get('feed', '')}: {a.get('title', '')[:80]}")
    print()

    print("[3/3] Generating improvement plan...")
    plan = generate_improvement_plan(scored)
    print(f"  Status: {plan['status']}")
    items = plan.get("plan", [])
    print(f"  Items: {len(items)}")
    for it in items[:5]:
        print(f"    #{it['rank']} [{it.get('impact', '?')}] {it['title'][:70]}")
    print()

    with open(PLAN_FILE, "w") as f:
        json.dump(plan, f, indent=2)
    print(f"  Saved to: {PLAN_FILE}")
    print("=" * 70)
    return json.dumps(plan, indent=2)

if __name__ == "__main__":
    main()
