"""Bounded autonomous research; read-only tools and observable provenance only."""

import asyncio
import copy
import math
from collections.abc import Mapping

from agent_contracts import AgentContractError, parse_json_object, validate_research_dossier
from agent_prompts import (
    RESEARCH_PROMPT_VERSION, SKILL_REGISTRY, build_research_turn_prompt,
    detect_active_skill_signals, resolve_editorial_prompt,
)
from outbound_web import PublicWebClient, WebSearchTool
from editorial_runtime import BudgetExceeded
from agent_harness import AgentHarness, ToolSpec, Continue, Done, HarnessTimeout
from article_history import HistorySession, build_history_context


class ResearchUnavailable(AgentContractError):
    def __init__(self, message, observations=None):
        super().__init__(message)
        self.observations = copy.deepcopy(observations or [])


_ACTION_ARGUMENT = {
    "search_web": "query",
    "fetch_url": "url",
    "find_similar_articles": "topic",
    "get_site_article": "slug",
    "load_skill": "skill",
    "finish_research": "dossier",
    "abandon_candidate": "dossier",
}
_DOSSIER_FIELDS = frozenset({
    "decision", "topic", "primary_search_intent", "audience", "confirmed_facts",
    "uncertainties", "sources", "unique_angle", "existing_article_slug",
    "reasoning_summary", "replacement_topic",
})
_OBSERVATION_CHARS = 16000
_TEXT_CHARS = 12000
_MAX_ROWS = 20


def research_action_schema():
    """Provider-level public shape; local parsing still binds action to argument."""
    def obj(properties, required=None):
        return {"type": "object", "properties": properties,
                "required": list(properties) if required is None else required,
                "additionalProperties": False}

    text = {"type": "string", "minLength": 1}
    source = obj({"url": text, "role": text, "why_used": text,
                  "visited": {"type": "boolean"}}, ["url", "role", "why_used"])
    fact = obj({"claim": text, "source_urls": {
        "type": "array", "items": text, "minItems": 1}})
    dossier_fields = {
        "decision": {"type": "string", "enum": ["WRITE_NEW", "UPDATE_EXISTING", "ABANDON"]},
        "topic": text, "primary_search_intent": text, "audience": text,
        "confirmed_facts": {"type": "array", "items": fact},
        "uncertainties": {"type": "array", "items": text},
        "sources": {"type": "array", "items": source},
        "unique_angle": text, "existing_article_slug": {"type": ["string", "null"]},
        "reasoning_summary": text,
    }
    dossier = obj(dict(dossier_fields, replacement_topic=text), list(dossier_fields))
    arguments = [obj({key: {"type": "string", "minLength": 1, "maxLength": 4000}})
                 for key in ("query", "url", "topic", "slug", "skill")]
    arguments.append(obj({"dossier": dossier}))
    return obj({
        "action": {"type": "string", "enum": list(_ACTION_ARGUMENT)},
        "arguments": {"anyOf": arguments},
        "reason": {"type": "string", "minLength": 1, "maxLength": 500},
    })


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise AgentContractError(f"{name} must be a non-empty string")
    return value.strip()


def parse_research_action(payload):
    """Strictly validate a single public tool action, without dynamic dispatch."""
    data = parse_json_object(payload)
    if set(data) != {"action", "arguments", "reason"}:
        raise AgentContractError("action object requires exactly action, arguments, reason")
    name = _text(data["action"], "action")
    if name not in _ACTION_ARGUMENT:
        raise AgentContractError("unknown research action")
    reason = _text(data["reason"], "reason")
    if len(reason) > 500:
        raise AgentContractError("reason must be a short public summary (max 500 characters)")
    arguments = data["arguments"]
    argument = _ACTION_ARGUMENT[name]
    if not isinstance(arguments, dict) or set(arguments) != {argument}:
        raise AgentContractError(f"arguments must contain only {argument}")
    if argument == "dossier":
        dossier = arguments[argument]
        if not isinstance(dossier, dict) or set(dossier) - _DOSSIER_FIELDS:
            raise AgentContractError("dossier must be an object containing only public dossier fields")
        arguments = {argument: copy.deepcopy(dossier)}
    else:
        value = _text(arguments[argument], argument)
        if len(value) > 4000:
            raise AgentContractError(f"{argument} exceeds the argument character budget")
        arguments = {argument: value}
    return {"action": name, "arguments": arguments, "reason": reason}


def _bounded(value):
    """Clip leaves, not serialized JSON, keeping structure and provenance fields."""
    budget = [_OBSERVATION_CHARS]

    def visit(item, depth=0):
        if depth >= 8:
            return None
        if isinstance(item, str):
            length = min(len(item), _TEXT_CHARS, budget[0])
            budget[0] -= length
            return item[:length]
        if isinstance(item, Mapping):
            return {str(key)[:80]: visit(val, depth + 1)
                    for key, val in list(item.items())[:_MAX_ROWS]}
        if isinstance(item, (list, tuple)):
            return [visit(val, depth + 1) for val in item[:_MAX_ROWS]]
        if item is None or isinstance(item, (bool, int)):
            return item
        if isinstance(item, float) and math.isfinite(item):
            return item
        return None

    return visit(value)


def _rows(value, fields):
    if not isinstance(value, (list, tuple)):
        raise ValueError("Tool result must be a list of public objects")
    return [{field: row[field] for field in fields if field in row}
            for row in value[:_MAX_ROWS] if isinstance(row, Mapping)]


def _public_result(name, value):
    if name == "search_web":
        if isinstance(value,Mapping) and 'status' in value:
            return _bounded({key:value[key] for key in ('status','result','backend','attempts',
                             'failure','retrieval_incomplete') if key in value})
        return _bounded(_rows(value, ("url", "title", "snippet")))
    if name == "find_similar_articles":
        return build_history_context(_rows(value,
            ("slug", "title", "excerpt", "date", "category")))["related_articles"]
    if name == "get_site_article":
        if not isinstance(value, Mapping):
            raise ValueError("Site body must be a public object")
        return _bounded({key: value[key] for key in
            ("status", "result", "slug", "title", "excerpt", "date", "category", "content", "truncated")
            if key in value})
    if name == "load_skill":
        if not isinstance(value, Mapping):
            raise ValueError("Skill lookup result must be a public object")
        if value.get("status") == "not_found":
            return {"status": "not_found", "result": None}
        return _bounded({key: value[key] for key in (
            "name", "version", "trigger_description", "instructions", "output_schema",
        ) if key in value})
    if not isinstance(value, Mapping):
        raise ValueError("Fetch result must be a public object")
    return _bounded({key: value[key] for key in ("final_url", "title", "text", "html_excerpt")
                     if key in value})


class ResearchTools:
    """Injected safe public web clients and candidate-scoped read-only history."""

    def __init__(self, search_tool=None, public_web_client=None, *, history_session=None,
                 connection_factory=None):
        self.search_tool = search_tool if search_tool is not None else WebSearchTool()
        self.public_web_client = public_web_client if public_web_client is not None else PublicWebClient()
        if history_session is not None and not isinstance(history_session, HistorySession):
            raise TypeError("history_session must be a trusted HistorySession")
        self.history_session = (HistorySession(connection_factory) if history_session is None
                                else history_session)

    def search_web(self, query):
        function = getattr(self.search_tool,'search_report',self.search_tool.search)
        return _public_result("search_web", function(query))

    def fetch_url(self, url):
        return _public_result("fetch_url", self.public_web_client.fetch(url))

    def find_similar_articles(self, topic):
        return _public_result("find_similar_articles", self.history_session.search(topic))

    def get_site_article(self, slug):
        return _public_result("get_site_article", self.history_session.get_site_article(slug))


async def initial_history_observation(candidate, tools, *, runtime=None):
    """Program-owned lookup, charged once, before any editorial model response.

    Only an actual searched HistorySession can reuse a receipt. Caller JSON and
    legacy recent lists cannot claim this read has occurred.
    """
    pieces = [candidate.get(key) for key in ("title", "topic")]
    keywords = candidate.get("keywords", [])
    pieces.extend([keywords] if isinstance(keywords, str) else
                  keywords if isinstance(keywords, (list, tuple)) else [])
    query = " ".join(item.strip() for item in pieces if isinstance(item, str) and item.strip())[:4000]
    action = {"action": "find_similar_articles", "arguments": {"topic": query or "anime news"},
              "reason": "Program initial site-history lookup from the candidate title and keywords."}
    session = getattr(tools, "history_session", None)
    trusted = isinstance(session, HistorySession)
    state = session.public_context() if trusted else None
    if state and state["status"] in ("ok", "no_terms"):
        return {**action, "status": state["status"],
                "result": _public_result("find_similar_articles", state["articles"])}
    if state and state["status"] == "unavailable":
        raise ResearchUnavailable("initial history lookup unavailable", [
            {**action, "status": "error", "result": None}])
    runtime = runtime or AgentHarness(stage="history", seconds=180)
    original = runtime.tools.get("find_similar_articles")
    runtime.tools["find_similar_articles"] = ToolSpec(
        (lambda _query: session.search(candidate)) if trusted else tools.find_similar_articles, "topic")
    try:
        raw = await runtime.call_tool(action)
        result = _public_result("find_similar_articles", raw)
        status = session.public_context()["status"] if trusted else "ok"
        return {**action, "status": status, "result": result}
    except asyncio.TimeoutError:
        raise ResearchUnavailable("initial history lookup timed out", [
            {**action, "status": "timeout", "result": None}]) from None
    except Exception:
        raise ResearchUnavailable("initial history lookup unavailable", [
            {**action, "status": "error", "result": None}]) from None
    finally:
        if original is None:
            runtime.tools.pop("find_similar_articles", None)
        else:
            runtime.tools["find_similar_articles"] = original


def _finish(action, observed_urls, fetched_urls, peer_slugs):
    dossier = validate_research_dossier(action["arguments"]["dossier"])
    if action["action"] == "abandon_candidate" and dossier["decision"] != "ABANDON":
        raise AgentContractError("abandon_candidate must produce ABANDON")
    if "replacement_topic" in dossier:
        dossier["replacement_topic"] = _text(dossier["replacement_topic"], "replacement_topic")
    dossier["uncertainties"] = [_text(item, "uncertainty") for item in dossier["uncertainties"]]
    if dossier["decision"] == "UPDATE_EXISTING" and dossier["existing_article_slug"] not in peer_slugs:
        raise AgentContractError("update slug must have been observed in site peer lookup")
    sources = []
    for source in dossier["sources"]:
        if (not isinstance(source, dict)
                or set(source) - {"url", "role", "why_used", "visited"}):
            raise AgentContractError("source must be an object with only public source fields")
        public_source = {key: _text(source.get(key), f"source {key}")
                         for key in ("url", "role", "why_used")}
        if "visited" in source and not isinstance(source["visited"], bool):
            raise AgentContractError("source visited must be a boolean")
        url = public_source["url"]
        if url not in observed_urls:
            raise AgentContractError("source URL was not observed by a public tool")
        sources.append(public_source)
        sources[-1]["visited"] = url in fetched_urls
    source_urls = {source["url"] for source in sources}
    facts = []
    for fact in dossier["confirmed_facts"]:
        if not isinstance(fact, dict) or set(fact) != {"claim", "source_urls"}:
            raise AgentContractError("confirmed fact must contain only claim and source_urls")
        claim = _text(fact.get("claim"), "confirmed fact claim")
        urls = fact.get("source_urls")
        if not isinstance(urls, list) or not urls:
            raise AgentContractError("confirmed fact requires source_urls")
        urls = [_text(url, "fact source URL") for url in urls]
        if any(url not in fetched_urls or url not in source_urls for url in urls):
            raise AgentContractError("confirmed fact source must be listed and successfully fetched")
        facts.append({"claim": claim, "source_urls": urls})
    dossier["sources"] = sources
    dossier["confirmed_facts"] = facts
    return dossier


async def run_research_agent(candidate, model_call, tools, *, max_steps=6,
                             total_timeout_seconds=180, now=None, progressive_skills=False):
    """Let the model select bounded, read-only actions and validate its dossier."""
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1:
        raise AgentContractError("max_steps must be a positive integer")
    if (isinstance(total_timeout_seconds, bool)
            or not isinstance(total_timeout_seconds, (int, float))
            or not math.isfinite(total_timeout_seconds) or total_timeout_seconds <= 0):
        raise AgentContractError("total_timeout_seconds must be positive and finite")
    if not isinstance(candidate, Mapping):
        raise AgentContractError("candidate must be an object")
    from agent_runtime_context import candidate_date, trusted_server_context
    server_context = trusted_server_context(now)
    seed = _bounded({key: candidate[key] for key in ("id", "title", "link", "text_content", "category", "topic", "keywords")
                     if key in candidate})
    if "date" in candidate:
        seed["date"] = candidate_date(candidate["date"])

    observations = []
    async def run():
        from source_catalog import source_observation
        supplied = source_observation(candidate)
        if supplied:
            observations.append(_bounded(supplied))
        correction_used = False
        observed_urls, fetched_urls, peer_slugs = set(), set(), set()
        if supplied:
            urls = {supplied['arguments']['url'],supplied['result']['final_url']}
            observed_urls.update(urls)
            fetched_urls.update(urls)
        runtime = AgentHarness(stage='research', seconds=total_timeout_seconds,
            metadata={'prompt_version': RESEARCH_PROMPT_VERSION}, tools={
            'search_web': ToolSpec(tools.search_web, 'query'),
            'fetch_url': ToolSpec(tools.fetch_url, 'url'),
            'find_similar_articles': ToolSpec(tools.find_similar_articles, 'topic'),
            'get_site_article': ToolSpec(tools.get_site_article, 'slug'),
            'load_skill': ToolSpec(lambda name: SKILL_REGISTRY.load('research', name), 'skill'),
        })
        try:
            initial = await initial_history_observation(candidate, tools, runtime=runtime)
        except ResearchUnavailable as exc:
            raise ResearchUnavailable(str(exc), observations + exc.observations) from None
        observations.append(initial)
        peer_slugs.update(row["slug"] for row in initial["result"] if row.get("slug"))
        step_count = 0
        force_signals = False
        agent_loaded = set()
        async def step():
            nonlocal step_count, correction_used, force_signals
            step_count += 1
            prompt = build_research_turn_prompt(seed, observations, step_count, max_steps,
                                               server_context=server_context)
            bundle = resolve_editorial_prompt(
                "research", seed=seed, observations=observations,
                agent_loaded=agent_loaded, progressive=progressive_skills,
                force_signals=force_signals,
            )
            # Provider failures are not action-format failures. Keep the await
            # outside this handler, and never retry terminal evidence checks.
            session = getattr(tools, 'history_session', None)
            if isinstance(session, HistorySession):
                session.record_prompt_usage('research', prompt)
            raw_action = await runtime.call_prompt(model_call, bundle, prompt)
            try:
                action = parse_research_action(raw_action)
            except AgentContractError:
                if correction_used:
                    raise
                correction_used = True
                correction_prompt = build_research_turn_prompt(
                    seed, observations, step_count, max_steps,
                    server_context=server_context, format_error=True,
                )
                if isinstance(session, HistorySession):
                    session.record_prompt_usage('research', correction_prompt)
                corrected = await runtime.call_prompt(model_call, bundle, correction_prompt)
                action = parse_research_action(corrected)
            name, arguments = action["action"], action["arguments"]
            if name in ("finish_research", "abandon_candidate"):
                if progressive_skills and not force_signals and step_count < max_steps:
                    required = set(detect_active_skill_signals("research", seed=seed, observations=observations))
                    if required - agent_loaded:
                        force_signals = True
                        observations.append({
                            "action": "controller_skill_gate",
                            "status": "forced",
                            "forced_skills": sorted(required - agent_loaded),
                        })
                        return Continue
                dossier = _finish(action, observed_urls, fetched_urls, peer_slugs)
                violations = SKILL_REGISTRY.validate_output(
                    "research", [s.name for s in bundle.skills], dossier,
                )
                if violations:
                    raise AgentContractError("; ".join(violations))
                failed_search = any(o.get('action')=='search_web' and
                    (isinstance(o.get('result'),dict) and o['result'].get('status') in
                     ('error','timeout','empty') or o.get('result')==[]
                     or isinstance(o.get('result'),dict) and 'error' in o['result']) for o in observations)
                failed_search = failed_search or any(isinstance(o.get('result'),dict) and
                    'error' in o['result'] for o in observations)
                if dossier['decision']=='ABANDON' and failed_search and not dossier['confirmed_facts']:
                    raise ResearchUnavailable('Research incomplete after unavailable/empty discovery; source retained',observations)
                observations.append({**action, "arguments": {"dossier": _bounded(dossier)},
                                     "result": {"decision": dossier["decision"]}})
                dossier["research_actions"] = observations
                dossier["prompt_version"] = RESEARCH_PROMPT_VERSION
                return Done(dossier)
            try:
                raw = await runtime.call_tool(action)
                result = _public_result(name, raw)
            except HarnessTimeout:
                raise ResearchUnavailable('research timed out before terminal decision', observations) from None
            except BudgetExceeded:
                raise ResearchUnavailable('Research budget exhausted',observations) from None
            except Exception as exc:
                if name == "find_similar_articles":
                    observations.append({**action, "status": "error", "result": None})
                    raise ResearchUnavailable("site history lookup unavailable", observations) from None
                result = {"error": f"{type(exc).__name__}: {exc}"[:1000]}
            if "error" not in result:
                if name == "search_web":
                    rows = result.get('result',[]) if isinstance(result,dict) else result
                    observed_urls.update(row["url"] for row in rows
                                         if isinstance(row.get("url"), str) and row["url"])
                elif name == "fetch_url":
                    # The requested URL is an alias of the actually returned final page.
                    final_url = result.get("final_url")
                    if isinstance(final_url, str) and final_url:
                        fetched_urls.update((arguments["url"], final_url))
                        observed_urls.update((arguments["url"], final_url))
                elif name == "find_similar_articles":
                    peer_slugs.update(row["slug"] for row in result
                                      if isinstance(row.get("slug"), str) and row["slug"])
                elif name == "load_skill" and isinstance(result, dict) and result.get("name"):
                    agent_loaded.add(result["name"])
            observation = {**action, "result": result}
            if name == "load_skill" and isinstance(result, dict) and result.get("status") == "not_found":
                observation = {**action, "status": "not_found", "result": None}
            session = getattr(tools, "history_session", None)
            if name == "find_similar_articles" and isinstance(session, HistorySession):
                observation["status"] = session.public_context()["status"]
            observations.append(observation)
            return Continue

        return await runtime.run(step, has_next=lambda: step_count < max_steps,
            exhausted=lambda: ResearchUnavailable('research step budget exhausted without terminal decision', observations))

    try:
        return await run()
    except asyncio.TimeoutError as exc:
        raise ResearchUnavailable("research timed out before terminal decision",observations) from exc


__all__ = ["ResearchTools", "parse_research_action", "run_research_agent"]
