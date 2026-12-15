"""Independent fail-closed AI review, bound to the public content it inspected."""

import asyncio
import copy
import hashlib
import json
import math
import os
from collections.abc import Mapping

from agent_contracts import (
    AgentContractError, DIMENSION_WEIGHTS, parse_json_object, validate_quality_judgment,
)
from agent_prompts import (
    QUALITY_JUDGE_PROMPT_VERSION,
    SKILL_REGISTRY,
    build_quality_review_turn_prompt,
    detect_active_skill_signals,
    public_article_snapshot,
    resolve_editorial_prompt,
    review_claim_sources,
    review_claim_targets,
    schedule_follow_up_needed,
)
from review_protocol import (
    ReviewUnavailable, make_observation, parse_review_action, validate_claim_checks, validate_verification_refs,
)
from editorial_runtime import remaining_seconds, BudgetExceeded
from agent_harness import AgentHarness, ToolSpec, Continue, Done


def article_review_fingerprint(article):
    """Structural review binding only; this hash never scores or judges content."""
    if not isinstance(article, Mapping):
        raise AgentContractError("article must be an object")
    try:
        serialized = json.dumps(public_article_snapshot(article), ensure_ascii=False,
                                sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise AgentContractError("public article content must be JSON serializable") from exc
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _dispatch_tool(tools, action):
    """Explicit read-only dispatch. No model-selected attribute access."""
    name, arguments = action["action"], action["arguments"]
    if name == "search_web":
        return tools.search_web(arguments["query"])
    if name == "fetch_url":
        return tools.fetch_url(arguments["url"])
    if name == "find_similar_articles":
        return tools.find_similar_articles(arguments["topic"])
    if name == "get_site_article":
        return tools.get_site_article(arguments["slug"])
    if name == "load_skill":
        return SKILL_REGISTRY.load("review", arguments["skill"])
    raise AgentContractError("unsupported review tool")


def _execute_tool(tools, action):
    # Source timeouts are observations, distinct from the controller's wait limit.
    try:
        return _dispatch_tool(tools, action)
    except (TimeoutError, asyncio.TimeoutError):
        return {"status": "timeout", "result": None}
    except Exception:
        return {"status": "error", "result": None}


async def judge_article_quality(article, research_dossier, peer_articles, model_call, *,
                               tools=None, max_tool_calls=6, max_model_calls=8,
                               total_timeout_seconds=180, max_attempts=2,
                               technical_eligibility=None, now=None, history_session=None,
                               progressive_skills=False):
    """Execute a fresh, bounded review; only the model supplies an editorial verdict.

    model_call must accept keyword timeout_seconds. Invalid formatting/references
    share at most one correction within the same global model/tool/time budgets.
    """
    if (isinstance(max_attempts, bool) or not isinstance(max_attempts, int)
            or max_attempts < 1):
        raise AgentContractError("max_attempts must be a positive integer")
    for name, value, minimum in (("max_tool_calls", max_tool_calls, 0),
                                 ("max_model_calls", max_model_calls, 1)):
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise AgentContractError(f"{name} must be an integer >= {minimum}")
    if (isinstance(total_timeout_seconds, bool)
            or not isinstance(total_timeout_seconds, (int, float))
            or (isinstance(total_timeout_seconds, float) and not math.isfinite(total_timeout_seconds))
            or total_timeout_seconds < 0):
        raise AgentContractError("total_timeout_seconds must be finite and non-negative")
    max_tool_calls, max_model_calls = min(max_tool_calls, 6), min(max_model_calls, 8)
    total_timeout_seconds = min(total_timeout_seconds, 180, remaining_seconds())
    if not isinstance(article, Mapping) or not isinstance(research_dossier, Mapping):
        raise AgentContractError("article and research_dossier must be objects")
    if not isinstance(peer_articles, (list, tuple)):
        raise AgentContractError("peer_articles must be a list")
    # Capture before awaiting the model; concurrent edits must invalidate this review.
    snapshot = public_article_snapshot(article)
    fingerprint = article_review_fingerprint(snapshot)
    dossier, peers = copy.deepcopy(research_dossier), copy.deepcopy(peer_articles)
    technical = copy.deepcopy(technical_eligibility)
    from agent_runtime_context import trusted_server_context
    server_context = trusted_server_context(now)
    targets = review_claim_targets(snapshot, technical, server_context)
    from article_history import HistorySession
    if history_session is not None and not isinstance(history_session, HistorySession):
        raise AgentContractError("history_session must be a trusted HistorySession")
    loop = asyncio.get_running_loop()
    def get_tools():
        nonlocal tools
        if tools is None:
            from review_tools import ReviewTools
            tools = ReviewTools() if history_session is None else ReviewTools(history_session=history_session)
        return tools

    # Names and argument fields are registered by the program, never by the model.
    registered = {}
    for name, argument in (('search_web', 'query'), ('fetch_url', 'url'),
                           ('find_similar_articles', 'topic'), ('get_site_article', 'slug'),
                           ('load_skill', 'skill')):
        registered[name] = ToolSpec(
            lambda value, name=name, argument=argument: _execute_tool(get_tools(),
                {'action': name, 'arguments': {argument: value}}), argument)
    runtime = AgentHarness(stage='review', seconds=total_timeout_seconds, tools=registered,
        metadata={'prompt_version': QUALITY_JUDGE_PROMPT_VERSION, 'article_fingerprint': fingerprint})
    started, deadline = runtime.started, runtime.deadline
    observations = []
    model_calls = tool_calls = corrections = 0
    tools_blocked = False
    correction = None
    repair_terminal = False
    agent_loaded = set()
    force_signals = False

    def budget_usage():
        return {
            "model_calls": model_calls, "tool_calls": tool_calls,
            "max_model_calls": max_model_calls, "max_tool_calls": max_tool_calls,
            "total_timeout_seconds": total_timeout_seconds,
            "elapsed_seconds": max(0, loop.time() - started),
            "observation_chars": _json_size(observations),
        }

    def unavailable(category):
        error = ReviewUnavailable(f"quality review unavailable: {category}")
        error.review_diagnostic = {
            "review_actions": copy.deepcopy(observations), "verification_refs": [],
            "budget_usage": budget_usage(), "prompt_version": QUALITY_JUDGE_PROMPT_VERSION,
            "article_fingerprint": fingerprint, "failure_category": category,
        }
        return error

    # Public summaries from this candidate, never an unfiltered caller recent list.
    if tools is None or history_session is not None or isinstance(getattr(tools, 'history_session', None), HistorySession):
        adapter = get_tools()
        if history_session is None:
            history_session = adapter.history_session
        elif getattr(adapter, 'history_session', None) is not history_session:
            raise AgentContractError("review tools must share the supplied history_session")
        # A standalone review can choose zero tools. An unsearched session has
        # no peers to claim; it may search/read autonomously within its own budget.
        if history_session.public_context()['status'] == 'unavailable':
            raise unavailable('history_lookup_unavailable')

    async def step():
        nonlocal model_calls, tool_calls, corrections, tools_blocked, correction, repair_terminal, force_signals
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise unavailable("timeout")
        # Include JSON list separators in the aggregate 48k observation budget.
        chars_left = 48000 - _json_size(observations) - (2 if observations else 0)
        try:
            make_observation(
                {"action": "fetch_url", "arguments": {"url": "x"}, "reason": "x"},
                {"status": "pending", "result": None}, f"review-{tool_calls + 1}",
                max(0, chars_left),
            )
        except ReviewUnavailable:
            tools_blocked = True
        final_turn = (repair_terminal or tools_blocked or tool_calls >= max_tool_calls
                      or model_calls + 1 == max_model_calls or chars_left <= 0)
        try:
            history_context = history_session.public_context() if history_session is not None else None
            current_peers = history_context['articles'] if history_context is not None else peers
            sources = review_claim_sources(dossier, observations) if targets else {}
            follow_up = schedule_follow_up_needed(targets, observations, sources, can_use_tools=not final_turn)
            claim_policy = {
                "targets": targets,
                "allowed_body_sources": [{"id": key, "url": body["url"]} for key, body in sources.items()],
                "follow_up_required_if_unresolved": follow_up,
                "terminal_claim_checks_shape": [
                    {"check_id": target["id"], "assessment": "unresolved", "source_id": "", "source_excerpt": ""}
                    for target in targets
                ],
                "instruction": (
                    "Do not omit claim_checks. Replace example values with the actual checks. Use 'supported' "
                    "or 'contradicted' with the ID and a verbatim excerpt of the decisive body; use 'unresolved' "
                    "with empty source fields if no body resolves it. Compare what a number measures. For an "
                    "elapsed_preview_date, use 'contradicted' and quote the original dated schedule if provided. "
                    "Name the tense change explicitly without claiming the event happened. A search link is not a body. "
                    "Give a specific necessary change for a contradicted or unresolved claim."
                ),
            } if targets else None
            prompt = build_quality_review_turn_prompt(
                snapshot, dossier, current_peers, observations,
                steps_left=max_model_calls - model_calls,
                tool_calls_left=0 if tools_blocked else max_tool_calls - tool_calls,
                observation_chars_left=max(0, chars_left), final_turn=final_turn,
                correction=correction, technical_eligibility=technical,
                server_context=server_context,
                history_context=history_context,
                claim_check_policy=claim_policy,
            )
            bundle = resolve_editorial_prompt(
                "review", article=snapshot, dossier=dossier, observations=observations,
                technical=technical, peers=current_peers,
                agent_loaded=agent_loaded, progressive=progressive_skills,
                force_signals=force_signals,
            )
        except (TypeError, ValueError) as exc:
            raise AgentContractError("quality review context must contain valid public JSON data") from exc
        # Keep precise terminal repair guidance across the correction turn.
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise unavailable("timeout")
        model_calls += 1
        if history_session is not None:
            history_session.record_prompt_usage('review', prompt)
        try:
            response = await runtime.call_prompt(
                model_call, bundle, prompt, timeout_seconds=remaining)
        except asyncio.TimeoutError:
            raise unavailable("timeout") from None
        except Exception:
            raise unavailable("model_request_failed") from None
        if deadline - loop.time() <= 0:
            raise unavailable("timeout")
        try:
            action = parse_review_action(response)
        except (AgentContractError, RecursionError) as exc:
            if corrections >= min(max_attempts - 1, 1):
                raise unavailable("invalid_action_contract") from None
            corrections += 1
            try:
                from agent_contracts import parse_json_object
                repair_terminal = parse_json_object(response).get('action')=='finish_review'
            except Exception:
                pass
            # Fixed feedback only: do not replay malformed output or writer history.
            correction = {
                "correction_attempt": 1,
                "error": str(exc)[:700],
                "instruction": "Return exactly action, arguments, reason. For finish_review put a "
                               "valid seven-dimension judgment and verification_refs inside "
                               "arguments.judgment. Use the same observed public data; never invent evidence.",
            }
            return Continue

        if action["action"] == "finish_review":
            judgment = action["arguments"]["judgment"]
            if progressive_skills and not force_signals:
                required = set(detect_active_skill_signals(
                    "review", article=snapshot, dossier=dossier, observations=observations,
                    technical=technical, peers=current_peers,
                ))
                missing = sorted(required - agent_loaded)
                if missing:
                    force_signals = True
                    if corrections < min(max_attempts - 1, 1) and model_calls < max_model_calls:
                        corrections += 1
                        repair_terminal = False
                        correction = {
                            "correction_attempt": 1,
                            "failure_category": "missing_required_skill",
                            "forced_skills": missing,
                            "instruction": (
                                "Program detected material review signals requiring editorial skill SOPs "
                                "(" + ", ".join(missing) + ") that were not loaded via load_skill. "
                                "Forced guidance has now been injected into trusted_editorial_skills; "
                                "reassess the draft under that guidance within the remaining budget."
                            ),
                        }
                        return Continue
                    bundle = resolve_editorial_prompt(
                        "review", article=snapshot, dossier=dossier, observations=observations,
                        technical=technical, peers=current_peers,
                        agent_loaded=agent_loaded, progressive=progressive_skills,
                        force_signals=True,
                    )
            result = validate_quality_judgment(judgment)
            try:
                refs = validate_verification_refs(judgment["verification_refs"], observations)
            except AgentContractError:
                if corrections >= min(max_attempts - 1, 1) or model_calls >= max_model_calls:
                    raise unavailable("invalid_verification_refs") from None
                corrections += 1
                repair_terminal = False  # a real tool may resolve the missing evidence
                correction = {
                    'correction_attempt':1,
                    'failure_category':'invalid_verification_refs',
                    'error':'References do not match successful review tool records or exceed their scope.',
                    'instruction':'Reassess the article and submit a NEW editorial judgment. '
                        'Use only the allowed_references in verification_policy. If none exist, '
                        'verification_refs must be empty unless you first perform a useful tool check. '
                        'You may judge provided research without claiming independent verification. '
                        'Do not simply strip references and retain the rejected verdict; preserve '
                        'genuine corrections or unresolved issues. No new time or call budget is granted.',
                }
                return Continue
            try:
                checks = validate_claim_checks(judgment, targets, sources, follow_up_required=follow_up)
            except AgentContractError as exc:
                if corrections >= min(max_attempts - 1, 1) or model_calls >= max_model_calls:
                    raise unavailable("incomplete_claim_check") from None
                corrections += 1
                repair_terminal = False
                correction = {
                    "correction_attempt": 1, "failure_category": "incomplete_claim_check",
                    "instruction": str(exc) + " Reassess the claim using the current prompt and remaining budget.",
                }
                return Continue
            skill_violations = SKILL_REGISTRY.validate_output(
                "review", [s.name for s in bundle.skills], judgment,
                context={"targets": targets, "dossier": dossier},
            )
            if skill_violations:
                if corrections >= min(max_attempts - 1, 1) or model_calls >= max_model_calls:
                    raise unavailable("skill_validation_failed")
                corrections += 1
                repair_terminal = False
                correction = {
                    "correction_attempt": 1,
                    "failure_category": "skill_validation_failed",
                    "instruction": "; ".join(skill_violations) + " Reassess using the loaded skill guidance.",
                }
                return Continue
            result.update(review_actions=copy.deepcopy(observations), verification_refs=refs,
                          budget_usage=budget_usage(), prompt_version=QUALITY_JUDGE_PROMPT_VERSION,
                          article_fingerprint=fingerprint,
                          loaded_skills=[
                              {"name": s.name, "version": s.version,
                               "mode": bundle.load_modes.get(s.name, "forced")}
                              for s in bundle.skills
                          ])
            if checks:
                result["claim_checks"] = checks
            return Done(result)
        if final_turn:
            raise unavailable("budget_exhausted")

        correction = None

        identity = f"review-{tool_calls + 1}"
        try:
            pending = make_observation(action, {"status": "pending", "result": None},
                                       identity, chars_left)
        except ReviewUnavailable:
            # Preserve prior evidence and spend no tool call when its identity cannot fit.
            tools_blocked = True
            return Continue
        observations.append(pending)
        tool_calls += 1
        remaining = deadline - loop.time()
        if remaining <= 0:
            observations[-1] = make_observation(action, {"status": "timeout", "result": None},
                                                identity, chars_left)
            raise unavailable("timeout")
        try:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError()
            raw = await runtime.call_tool(action, observation_id=identity)
        except BudgetExceeded:
            raise unavailable('budget_exhausted') from None
        except asyncio.TimeoutError:
            # wait_for stops waiting, not the synchronous worker. The worker cannot
            # access observations, so a late return never rewrites the returned trace.
            observations[-1] = make_observation(action, {"status": "timeout", "result": None},
                                                identity, chars_left)
            raise unavailable("timeout") from None
        except Exception:
            raw = {"status": "error", "result": None}
        observations[-1] = make_observation(action, raw, identity, chars_left)
        if (action["action"] == "load_skill" and observations[-1]["status"] == "ok"
                and isinstance(observations[-1].get("result"), Mapping)
                and observations[-1]["result"].get("name")):
            agent_loaded.add(observations[-1]["result"]["name"])
        return Continue

    try:
        return await runtime.run(step, has_next=lambda: model_calls < max_model_calls,
                                 exhausted=lambda: unavailable('budget_exhausted'))
    except asyncio.TimeoutError:
        raise unavailable('timeout') from None


SPECIALIST_ORDER = ("fact_date", "archive_diff", "multilingual_qa")
SPECIALIST_SPECS = {
    "fact_date": {
        "tools": ("search_web", "fetch_url", "load_skill"),
        "dimensions": ("evidence", "depth"),
        "owns_claim_checks": True,
        "focus": (
            "Specialist role: Fact & Schedule Verifier. Verify primary source support, release/broadcast "
            "schedules, elapsed preview dates, and statistical scopes. Only external web/source tools and "
            "load_skill are permitted."
        ),
    },
    "archive_diff": {
        "tools": ("find_similar_articles", "get_site_article", "load_skill"),
        "dimensions": ("intent", "originality"),
        "owns_claim_checks": False,
        "focus": (
            "Specialist role: Site Archive & Incremental Value Reviewer. Compare against observed site peers, "
            "detect duplicate event pages, and verify UPDATE_EXISTING preserves valid canonical content. "
            "Only site-archive tools and load_skill are permitted."
        ),
    },
    "multilingual_qa": {
        "tools": ("load_skill",),
        "dimensions": ("structure", "on_page", "localization_media"),
        "owns_claim_checks": False,
        "focus": (
            "Specialist role: Multilingual Consistency & Presentation QA. Verify date/number/entity alignment "
            "across en/zh/ja/ko translations, safe HTML structure, and search metadata fidelity."
        ),
    },
}
_TOOL_ARGUMENTS = {
    "search_web": "query",
    "fetch_url": "url",
    "find_similar_articles": "topic",
    "get_site_article": "slug",
    "load_skill": "skill",
}
_FINDING_SEVERITIES = ("blocker", "minor")


def _validate_specialist_findings(raw_findings, owned_dimensions, specialist_name):
    if not isinstance(raw_findings, list):
        raise AgentContractError("specialist findings must be a list")
    cleaned = []
    for item in raw_findings:
        if not isinstance(item, Mapping):
            raise AgentContractError("each finding must be an object")
        dimension = item.get("dimension")
        if not isinstance(dimension, str) or dimension not in owned_dimensions:
            raise AgentContractError(
                f"finding dimension for {specialist_name} must be one of {owned_dimensions}"
            )
        severity = item.get("severity")
        if severity not in _FINDING_SEVERITIES:
            raise AgentContractError("finding severity must be blocker or minor")
        issue = item.get("issue")
        fix = item.get("suggested_fix")
        if not isinstance(issue, str) or not issue.strip() or len(issue) > 1000:
            raise AgentContractError("finding issue must be a non-empty string <= 1000 chars")
        if not isinstance(fix, str) or not fix.strip() or len(fix) > 1000:
            raise AgentContractError("finding suggested_fix must be a non-empty string <= 1000 chars")
        locator = item.get("locator")
        if not isinstance(locator, Mapping):
            locator = {}
        clean_locator = {}
        for key in ("locale", "field", "excerpt"):
            val = locator.get(key)
            if isinstance(val, str) and val.strip():
                clean_locator[key] = val.strip()[:320]
        cleaned.append({
            "specialist": specialist_name,
            "dimension": dimension,
            "severity": severity,
            "locator": clean_locator,
            "issue": issue.strip(),
            "suggested_fix": fix.strip(),
        })
    return cleaned


def parse_specialist_action(payload, specialist_name):
    """Validate specialist tool whitelist or terminal specialist report."""
    if specialist_name not in SPECIALIST_SPECS:
        raise AgentContractError("unknown specialist role")
    spec = SPECIALIST_SPECS[specialist_name]
    data = parse_json_object(payload)
    if set(data) != {"action", "arguments", "reason"}:
        raise AgentContractError("specialist action requires exactly action, arguments, reason")
    action_name = data.get("action")
    reason = data.get("reason")
    if not isinstance(action_name, str) or not action_name.strip():
        raise AgentContractError("specialist action must be a non-empty string")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise AgentContractError("specialist reason must be a non-empty string <= 500 chars")
    arguments = data.get("arguments")
    if not isinstance(arguments, dict):
        raise AgentContractError("specialist arguments must be an object")

    if action_name in ("finish_specialist_review", "finish_review"):
        key = "report" if action_name == "finish_specialist_review" else "judgment"
        if set(arguments) != {key} or not isinstance(arguments[key], dict):
            raise AgentContractError(f"terminal specialist action requires arguments.{key}")
        report = copy.deepcopy(arguments[key])
        verdict = report.get("verdict")
        if verdict not in ("SHIP", "REVIEW", "BLOCK"):
            raise AgentContractError("specialist verdict must be SHIP, REVIEW, or BLOCK")
        rec = report.get("recommended_action")
        if rec not in ("PUBLISH", "REVISE", "UPDATE_EXISTING", "ABANDON"):
            raise AgentContractError("invalid specialist recommended_action")
        summary = report.get("summary") or report.get("indexing_value_summary")
        if not isinstance(summary, str) or not summary.strip():
            raise AgentContractError("specialist summary must be non-empty")
        raw_dims = report.get("dimensions")
        if not isinstance(raw_dims, Mapping):
            raise AgentContractError("specialist dimensions must be an object")
        owned = spec["dimensions"]
        if any(dim not in raw_dims for dim in owned):
            raise AgentContractError(f"{specialist_name} must score owned dimensions {owned}")
        dims = {}
        for dim in owned:
            entry = raw_dims[dim]
            if (not isinstance(entry, Mapping)
                    or isinstance(entry.get("score"), bool)
                    or not isinstance(entry.get("score"), (int, float))
                    or not math.isfinite(entry["score"])
                    or not (0 <= entry["score"] <= 100)
                    or not isinstance(entry.get("reason"), str) or not entry["reason"].strip()
                    or not isinstance(entry.get("evidence"), list) or not entry["evidence"]):
                raise AgentContractError(f"invalid dimension payload for {dim}")
            dims[dim] = {
                "score": int(entry["score"]),
                "reason": entry["reason"].strip(),
                "evidence": [str(e) for e in entry["evidence"]],
            }
        raw_findings = report.get("findings")
        if raw_findings is None:
            # Adapt required_changes from legacy finish_review shape into structured findings.
            req = report.get("required_changes") or []
            default_sev = "blocker" if verdict in ("REVIEW", "BLOCK") else "minor"
            raw_findings = [
                {
                    "dimension": owned[0],
                    "severity": default_sev,
                    "locator": {},
                    "issue": str(change),
                    "suggested_fix": str(change),
                }
                for change in req if str(change).strip()
            ]
        findings = _validate_specialist_findings(raw_findings, owned, specialist_name)
        if verdict in ("REVIEW", "BLOCK") and not any(f["severity"] == "blocker" for f in findings):
            raise AgentContractError("REVIEW or BLOCK specialist report requires at least one blocker finding")
        if verdict == "SHIP" and any(f["severity"] == "blocker" for f in findings):
            raise AgentContractError("SHIP specialist report cannot contain blocker findings")
        refs = report.get("verification_refs", [])
        if not isinstance(refs, list):
            raise AgentContractError("verification_refs must be a list")
        normalized = {
            "verdict": verdict,
            "recommended_action": rec,
            "summary": summary.strip(),
            "findings": findings,
            "dimensions": dims,
            "verification_refs": refs,
        }
        if "claim_checks" in report:
            normalized["claim_checks"] = report["claim_checks"]
        return {"action": "finish_specialist_review", "arguments": {"report": normalized}, "reason": reason.strip()}

    if action_name not in spec["tools"]:
        raise AgentContractError(f"tool {action_name} is not permitted for specialist {specialist_name}")
    return parse_review_action(data)


async def _run_specialist_agent(
    specialist_name, snapshot, fingerprint, dossier, peers, call_fn, get_tools, *,
    history_session, technical, server_context, targets,
    max_tool_calls, max_model_calls, timeout_seconds, max_attempts, progressive_skills,
):
    from harness_trace import trace_span

    spec = SPECIALIST_SPECS[specialist_name]
    registered = {}
    for tool_name in spec["tools"]:
        arg = _TOOL_ARGUMENTS[tool_name]
        registered[tool_name] = ToolSpec(
            lambda value, name=tool_name, argument=arg: _execute_tool(
                get_tools(), {"action": name, "arguments": {argument: value}}
            ),
            arg,
        )
    loop = asyncio.get_running_loop()
    runtime = AgentHarness(
        stage="review",
        seconds=timeout_seconds,
        tools=registered,
        metadata={
            "prompt_version": QUALITY_JUDGE_PROMPT_VERSION,
            "article_fingerprint": fingerprint,
            "subagents": specialist_name,
            "phase": "specialist_review",
        },
    )
    started, deadline = runtime.started, runtime.deadline
    observations = []
    model_calls = tool_calls = corrections = 0
    tools_blocked = False
    correction = None
    agent_loaded = set()
    force_signals = False
    specialist_targets = targets if spec["owns_claim_checks"] else ()

    def usage():
        return {
            "model_calls": model_calls,
            "tool_calls": tool_calls,
            "max_model_calls": max_model_calls,
            "max_tool_calls": max_tool_calls,
            "elapsed_seconds": max(0.0, loop.time() - started),
        }

    def incomplete(category):
        return {
            "specialist": specialist_name,
            "status": "incomplete",
            "failure_category": category,
            "review_actions": copy.deepcopy(observations),
            "verification_refs": [],
            "findings": [],
            "dimensions": {},
            "budget_usage": usage(),
        }

    async def step():
        nonlocal model_calls, tool_calls, corrections, tools_blocked, correction, force_signals
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise ReviewUnavailable("timeout")
        chars_left = 24000 - _json_size(observations) - (2 if observations else 0)
        if chars_left <= 256:
            tools_blocked = True
        final_turn = (tools_blocked or tool_calls >= max_tool_calls
                      or model_calls + 1 >= max_model_calls or chars_left <= 0)
        history_context = history_session.public_context() if history_session is not None else None
        current_peers = history_context["articles"] if history_context is not None else peers
        sources = review_claim_sources(dossier, observations) if specialist_targets else {}
        follow_up = schedule_follow_up_needed(
            specialist_targets, observations, sources, can_use_tools=("search_web" in spec["tools"] and not final_turn),
        )
        claim_policy = {
            "targets": specialist_targets,
            "allowed_body_sources": [{"id": key, "url": body["url"]} for key, body in sources.items()],
            "follow_up_required_if_unresolved": follow_up,
            "terminal_claim_checks_shape": [
                {"check_id": t["id"], "assessment": "unresolved", "source_id": "", "source_excerpt": ""}
                for t in specialist_targets
            ],
        } if specialist_targets else None

        base_prompt = build_quality_review_turn_prompt(
            snapshot, dossier, current_peers if specialist_name == "archive_diff" else [],
            observations,
            steps_left=max_model_calls - model_calls,
            tool_calls_left=0 if tools_blocked else max_tool_calls - tool_calls,
            observation_chars_left=max(0, chars_left),
            final_turn=final_turn,
            correction=correction,
            technical_eligibility=technical,
            server_context=server_context,
            history_context=history_context if specialist_name == "archive_diff" else None,
            claim_check_policy=claim_policy,
        )
        prompt_obj = json.loads(base_prompt)
        prompt_obj["specialist_assignment"] = {
            "specialist": specialist_name,
            "focus": spec["focus"],
            "owned_dimensions": list(spec["dimensions"]),
            "allowed_tools": list(spec["tools"]),
        }
        prompt = json.dumps(prompt_obj, ensure_ascii=False, allow_nan=False)
        bundle = resolve_editorial_prompt(
            "review", article=snapshot, dossier=dossier, observations=observations,
            technical=technical, peers=current_peers,
            agent_loaded=agent_loaded, progressive=progressive_skills,
            force_signals=force_signals,
        )

        remaining = deadline - loop.time()
        if remaining <= 0:
            raise ReviewUnavailable("timeout")
        model_calls += 1
        try:
            response = await runtime.call_prompt(call_fn, bundle, prompt, timeout_seconds=remaining)
        except asyncio.TimeoutError:
            raise ReviewUnavailable("timeout") from None
        except Exception:
            raise ReviewUnavailable("model_request_failed") from None

        try:
            action = parse_specialist_action(response, specialist_name)
        except (AgentContractError, RecursionError) as exc:
            if corrections >= min(max_attempts - 1, 1) or model_calls >= max_model_calls:
                raise ReviewUnavailable("invalid_action_contract") from None
            corrections += 1
            correction = {
                "correction_attempt": 1,
                "error": str(exc)[:500],
                "instruction": (
                    f"Use only tools allowed for {specialist_name} ({', '.join(spec['tools'])}) "
                    f"or finish_specialist_review scoring {spec['dimensions']}."
                ),
            }
            return Continue

        if action["action"] == "finish_specialist_review":
            report = action["arguments"]["report"]
            try:
                refs = validate_verification_refs(report["verification_refs"], observations)
            except AgentContractError:
                if corrections >= min(max_attempts - 1, 1) or model_calls >= max_model_calls:
                    raise ReviewUnavailable("invalid_verification_refs") from None
                corrections += 1
                correction = {
                    "correction_attempt": 1,
                    "failure_category": "invalid_verification_refs",
                    "instruction": "Cite only successful observations from THIS specialist's own tool executions.",
                }
                return Continue
            checks = []
            if specialist_targets:
                fake_judgment = {
                    "verdict": report["verdict"],
                    "claim_checks": report.get("claim_checks"),
                }
                try:
                    checks = validate_claim_checks(
                        fake_judgment, specialist_targets, sources, follow_up_required=follow_up,
                    )
                except AgentContractError as exc:
                    if corrections >= min(max_attempts - 1, 1) or model_calls >= max_model_calls:
                        raise ReviewUnavailable("incomplete_claim_check") from None
                    corrections += 1
                    correction = {
                        "correction_attempt": 1,
                        "failure_category": "incomplete_claim_check",
                        "instruction": str(exc),
                    }
                    return Continue
            out = {
                "specialist": specialist_name,
                "status": "ok",
                "verdict": report["verdict"],
                "recommended_action": report["recommended_action"],
                "summary": report["summary"],
                "findings": report["findings"],
                "dimensions": report["dimensions"],
                "verification_refs": refs,
                "review_actions": copy.deepcopy(observations),
                "loaded_skills": [
                    {"name": s.name, "version": s.version, "mode": bundle.load_modes.get(s.name, "forced")}
                    for s in bundle.skills
                ],
                "budget_usage": usage(),
            }
            if checks:
                out["claim_checks"] = checks
            return Done(out)

        if final_turn:
            raise ReviewUnavailable("budget_exhausted")
        correction = None
        identity = f"review-{specialist_name}-{tool_calls + 1}"
        pending = make_observation(action, {"status": "pending", "result": None}, identity, chars_left)
        observations.append(pending)
        tool_calls += 1
        try:
            raw = await runtime.call_tool(action, observation_id=identity)
        except BudgetExceeded:
            raise ReviewUnavailable("budget_exhausted") from None
        except asyncio.TimeoutError:
            observations[-1] = make_observation(action, {"status": "timeout", "result": None}, identity, chars_left)
            raise ReviewUnavailable("timeout") from None
        except Exception:
            raw = {"status": "error", "result": None}
        observations[-1] = make_observation(action, raw, identity, chars_left)
        if (action["action"] == "load_skill" and observations[-1]["status"] == "ok"
                and isinstance(observations[-1].get("result"), Mapping)
                and observations[-1]["result"].get("name")):
            agent_loaded.add(observations[-1]["result"]["name"])
        return Continue

    with trace_span("review." + specialist_name, phase="specialist_review", subagents=specialist_name) as span:
        try:
            done = await runtime.run(
                step,
                has_next=lambda: model_calls < max_model_calls,
                exhausted=lambda: ReviewUnavailable("budget_exhausted"),
            )
            span.update(verdict=done["verdict"], result_status="ok")
            return done
        except ReviewUnavailable as exc:
            cat = str(exc).split(": ")[-1]
            span.update(result_status="incomplete", failure_category=cat)
            return incomplete(cat)
        except asyncio.TimeoutError:
            span.update(result_status="incomplete", failure_category="timeout")
            return incomplete("timeout")
        except Exception:
            span.update(result_status="incomplete", failure_category="internal_error")
            return incomplete("internal_error")


def _editor_in_chief_aggregate(reports_by_name, fingerprint, total_timeout_seconds, elapsed_seconds,
                               re_review_dimensions=()):
    incomplete = [name for name in SPECIALIST_ORDER if reports_by_name[name].get("status") != "ok"]
    all_actions = []
    for name in SPECIALIST_ORDER:
        all_actions.extend(copy.deepcopy(reports_by_name[name].get("review_actions", ())))
    total_model_calls = sum(reports_by_name[n]["budget_usage"]["model_calls"] for n in SPECIALIST_ORDER)
    total_tool_calls = sum(reports_by_name[n]["budget_usage"]["tool_calls"] for n in SPECIALIST_ORDER)
    max_model_calls = sum(reports_by_name[n]["budget_usage"]["max_model_calls"] for n in SPECIALIST_ORDER)
    max_tool_calls = sum(reports_by_name[n]["budget_usage"]["max_tool_calls"] for n in SPECIALIST_ORDER)
    budget = {
        "model_calls": total_model_calls,
        "tool_calls": total_tool_calls,
        "max_model_calls": max_model_calls,
        "max_tool_calls": max_tool_calls,
        "total_timeout_seconds": total_timeout_seconds,
        "elapsed_seconds": elapsed_seconds,
        "observation_chars": _json_size(all_actions),
    }
    if incomplete:
        category = "specialist_incomplete:" + ",".join(incomplete)
        error = ReviewUnavailable("quality review unavailable: " + category)
        error.review_diagnostic = {
            "review_actions": all_actions,
            "verification_refs": [],
            "budget_usage": budget,
            "prompt_version": QUALITY_JUDGE_PROMPT_VERSION,
            "article_fingerprint": fingerprint,
            "failure_category": category,
            "specialist_reports": copy.deepcopy(reports_by_name),
        }
        raise error

    merged_dimensions = {}
    all_findings = []
    all_refs = []
    all_claims = []
    loaded_skills = []
    failed_dimensions = []
    summaries = []

    for name in SPECIALIST_ORDER:
        rep = reports_by_name[name]
        merged_dimensions.update(copy.deepcopy(rep["dimensions"]))
        all_findings.extend(copy.deepcopy(rep["findings"]))
        all_refs.extend(copy.deepcopy(rep["verification_refs"]))
        if rep.get("claim_checks"):
            all_claims.extend(copy.deepcopy(rep["claim_checks"]))
        for sk in rep.get("loaded_skills", ()):
            if sk not in loaded_skills:
                loaded_skills.append(copy.deepcopy(sk))
        summaries.append(f"[{name}] {rep['summary']}")
        has_blocker = any(f["severity"] == "blocker" for f in rep["findings"])
        if rep["verdict"] in ("REVIEW", "BLOCK") or has_blocker:
            failed_dimensions.append(name)

    blockers = [f for f in all_findings if f["severity"] == "blocker"]
    minors = [f for f in all_findings if f["severity"] == "minor"]

    if any(reports_by_name[n]["verdict"] == "BLOCK" for n in SPECIALIST_ORDER):
        verdict = "BLOCK"
        if any(reports_by_name[n]["recommended_action"] == "UPDATE_EXISTING" for n in SPECIALIST_ORDER):
            recommended_action = "UPDATE_EXISTING"
        else:
            recommended_action = "ABANDON"
        required_changes = [f"[{f['specialist']}/{f['dimension']}] {f['suggested_fix']}" for f in blockers] or [
            "Blocked by specialist editorial gate."
        ]
    elif failed_dimensions:
        verdict = "REVIEW"
        recommended_action = "REVISE"
        required_changes = [f"[{f['specialist']}/{f['dimension']}] {f['suggested_fix']}" for f in blockers]
    else:
        verdict = "SHIP"
        recommended_action = "PUBLISH"
        required_changes = []

    validate_verification_refs(all_refs, all_actions)
    judgment_payload = {
        "verdict": verdict,
        "recommended_action": recommended_action,
        "indexing_value_summary": " | ".join(summaries)[:2000],
        "required_changes": required_changes,
        "dimensions": merged_dimensions,
        "verification_refs": all_refs,
    }
    validated = validate_quality_judgment(judgment_payload)
    validated.update(
        review_mode="multi_agent",
        review_actions=all_actions,
        verification_refs=all_refs,
        budget_usage=budget,
        prompt_version=QUALITY_JUDGE_PROMPT_VERSION,
        article_fingerprint=fingerprint,
        loaded_skills=loaded_skills,
        specialist_reports=copy.deepcopy(reports_by_name),
        failed_dimensions=failed_dimensions,
        targeted_revision_plan=copy.deepcopy(blockers),
        advisory_notes=copy.deepcopy(minors),
    )
    if re_review_dimensions:
        validated["re_review_dimensions"] = list(re_review_dimensions)
    if all_claims:
        validated["claim_checks"] = all_claims
    return validated


async def judge_article_quality_multi_agent(
    article, research_dossier, peer_articles, model_call, *,
    tools=None, total_timeout_seconds=180, per_specialist_model_calls=4,
    per_specialist_tool_calls=3, max_attempts=2, technical_eligibility=None,
    now=None, history_session=None, progressive_skills=True,
    active_specialists=None, prior_specialist_reports=None,
):
    """Run 3 domain-isolated specialist review sub-agents in parallel and aggregate via Editor-in-Chief."""
    if not isinstance(article, Mapping) or not isinstance(research_dossier, Mapping):
        raise AgentContractError("article and research_dossier must be objects")
    if not isinstance(peer_articles, (list, tuple)):
        raise AgentContractError("peer_articles must be a list")
    if active_specialists is None:
        selected = SPECIALIST_ORDER
    else:
        selected = tuple(active_specialists)
        if not selected or any(name not in SPECIALIST_SPECS for name in selected):
            raise AgentContractError("active_specialists must be a non-empty subset of SPECIALIST_ORDER")
        if set(selected) != set(SPECIALIST_ORDER):
            if not isinstance(prior_specialist_reports, Mapping):
                raise AgentContractError("targeted re-review requires prior_specialist_reports for skipped specialists")
            for skipped in SPECIALIST_ORDER:
                if skipped not in selected and (
                    skipped not in prior_specialist_reports
                    or prior_specialist_reports[skipped].get("status") != "ok"
                    or prior_specialist_reports[skipped].get("verdict") != "SHIP"
                ):
                    raise AgentContractError(f"cannot skip specialist {skipped} without a prior passing report")

    total_timeout_seconds = min(float(total_timeout_seconds), 180.0, float(remaining_seconds()))
    snapshot = public_article_snapshot(article)
    fingerprint = article_review_fingerprint(snapshot)
    dossier = copy.deepcopy(research_dossier)
    peers = copy.deepcopy(peer_articles)
    technical = copy.deepcopy(technical_eligibility)
    from agent_runtime_context import trusted_server_context
    server_context = trusted_server_context(now)
    targets = review_claim_targets(snapshot, technical, server_context)
    from article_history import HistorySession
    if history_session is not None and not isinstance(history_session, HistorySession):
        raise AgentContractError("history_session must be a trusted HistorySession")

    tools_lock = asyncio.Lock()
    shared_tools = tools

    def get_tools():
        nonlocal shared_tools
        if shared_tools is None:
            from review_tools import ReviewTools
            shared_tools = ReviewTools() if history_session is None else ReviewTools(history_session=history_session)
        return shared_tools

    if shared_tools is None or history_session is not None or isinstance(getattr(shared_tools, "history_session", None), HistorySession):
        adapter = get_tools()
        if history_session is None:
            history_session = adapter.history_session
        elif getattr(adapter, "history_session", None) is not history_session:
            raise AgentContractError("review tools must share the supplied history_session")
        if history_session.public_context()["status"] == "unavailable":
            err = ReviewUnavailable("quality review unavailable: history_lookup_unavailable")
            err.review_diagnostic = {
                "review_actions": [], "verification_refs": [],
                "prompt_version": QUALITY_JUDGE_PROMPT_VERSION,
                "article_fingerprint": fingerprint,
                "failure_category": "history_lookup_unavailable",
            }
            raise err

    def resolve_call(name):
        if isinstance(model_call, Mapping):
            fn = model_call.get(name)
            if not callable(fn) and callable(getattr(fn, "call", None)):
                fn = fn.call
            if not callable(fn):
                raise AgentContractError(f"missing model callable for specialist {name}")
            return fn
        if not callable(model_call):
            raise AgentContractError("model_call must be a callable or specialist mapping")
        return model_call

    from harness_trace import trace_span
    loop = asyncio.get_running_loop()
    started = loop.time()
    re_review = selected if len(selected) < len(SPECIALIST_ORDER) else ()

    with trace_span(
        "review.coordinator",
        phase="multi_agent_review",
        article_fingerprint=fingerprint,
        subagents=",".join(selected),
        re_review_dimensions=",".join(re_review) if re_review else None,
    ) as coord_span:
        coros = [
            _run_specialist_agent(
                name, snapshot, fingerprint, dossier, peers, resolve_call(name), get_tools,
                history_session=history_session, technical=technical,
                server_context=server_context, targets=targets,
                max_tool_calls=min(int(per_specialist_tool_calls), 6),
                max_model_calls=min(int(per_specialist_model_calls), 6),
                timeout_seconds=total_timeout_seconds,
                max_attempts=max_attempts,
                progressive_skills=progressive_skills,
            )
            for name in selected
        ]
        results = await asyncio.gather(*coros)
        reports_by_name = {}
        for name in SPECIALIST_ORDER:
            if name in selected:
                reports_by_name[name] = results[selected.index(name)]
            else:
                carried = copy.deepcopy(prior_specialist_reports[name])
                carried["budget_usage"] = {
                    **carried["budget_usage"],
                    "model_calls": 0,
                    "tool_calls": 0,
                    "reused_from_prior_round": True,
                }
                reports_by_name[name] = carried

        elapsed = max(0.0, loop.time() - started)
        audit = _editor_in_chief_aggregate(
            reports_by_name, fingerprint, total_timeout_seconds, elapsed,
            re_review_dimensions=re_review,
        )
        coord_span.update(verdict=audit["verdict"], result_status="ok")
        return audit


_ALLOWED_PATCH_FIELDS_BY_SPECIALIST = {
    "multilingual_qa": frozenset({"translations", "excerpt", "meta_description", "schema_data"}),
    "fact_date": frozenset({"title", "content", "excerpt", "meta_description", "translations"}),
    "archive_diff": frozenset({"title", "content", "excerpt", "meta_description", "translations"}),
}


def apply_localized_revision(article, patch_payload, failed_specialists):
    """Apply bounded paragraph/locale patches while forbidding out-of-scope mutations."""
    patch = parse_json_object(patch_payload)
    updates = patch.get("updates") if "updates" in patch else patch
    if not isinstance(updates, Mapping) or not updates:
        raise AgentContractError("revision patch must provide a non-empty updates object")
    allowed_fields = set()
    for sp in failed_specialists:
        allowed_fields.update(_ALLOWED_PATCH_FIELDS_BY_SPECIALIST.get(sp, ()))
    disallowed = set(updates) - allowed_fields
    if disallowed:
        raise AgentContractError(
            "revision patch touched fields outside failed specialist scope: " + ", ".join(sorted(disallowed))
        )
    revised = copy.deepcopy(dict(article))
    for key, value in updates.items():
        if key == "translations":
            if not isinstance(value, Mapping) or not value:
                raise AgentContractError("translations patch must be a non-empty locale mapping")
            existing_tr = copy.deepcopy(dict(revised.get("translations") or {}))
            for locale, tr_patch in value.items():
                if locale not in ("en", "zh", "ja", "ko") or not isinstance(tr_patch, Mapping):
                    raise AgentContractError(f"invalid locale patch for {locale}")
                merged_locale = dict(existing_tr.get(locale) or {})
                for lkey, lval in tr_patch.items():
                    if lkey not in ("title", "html_content", "content", "meta_description", "excerpt"):
                        raise AgentContractError(f"disallowed translation patch field {lkey}")
                    if not isinstance(lval, str) or not lval.strip():
                        raise AgentContractError(f"translation patch {locale}.{lkey} must be non-empty text")
                    merged_locale[lkey] = lval
                existing_tr[locale] = merged_locale
            revised["translations"] = existing_tr
            if "zh" in value and set(failed_specialists) != {"multilingual_qa"}:
                zh_tr = existing_tr.get("zh") or {}
                if zh_tr.get("html_content"):
                    revised["content"] = zh_tr["html_content"]
                if zh_tr.get("title"):
                    revised["title"] = zh_tr["title"]
        else:
            if isinstance(value, str):
                if not value.strip():
                    raise AgentContractError(f"patched {key} must be non-empty")
                revised[key] = value
            elif key == "schema_data" and isinstance(value, dict):
                revised[key] = copy.deepcopy(value)
            else:
                raise AgentContractError(f"invalid value type for patched field {key}")
    return revised


async def orchestrate_multi_agent_review(
    article, research_dossier, peer_articles, model_call, *,
    revision_call=None, max_revision_rounds=1, tools=None,
    total_timeout_seconds=180, per_specialist_model_calls=4,
    per_specialist_tool_calls=3, technical_eligibility=None,
    now=None, history_session=None, progressive_skills=True,
):
    """Full collaborative loop: parallel specialist review -> localized revision -> targeted re-review."""
    current_article = copy.deepcopy(dict(article))
    audit = await judge_article_quality_multi_agent(
        current_article, research_dossier, peer_articles, model_call,
        tools=tools, total_timeout_seconds=total_timeout_seconds,
        per_specialist_model_calls=per_specialist_model_calls,
        per_specialist_tool_calls=per_specialist_tool_calls,
        technical_eligibility=technical_eligibility,
        now=now, history_session=history_session,
        progressive_skills=progressive_skills,
    )
    rounds = 0
    revision_history = []
    while (audit["verdict"] == "REVIEW" and revision_call is not None
           and rounds < max_revision_rounds and audit.get("failed_dimensions")):
        rounds += 1
        failed = tuple(audit["failed_dimensions"])
        revision_brief = {
            "round": rounds,
            "failed_dimensions": list(failed),
            "targeted_findings": audit["targeted_revision_plan"],
            "confirmed_facts": copy.deepcopy(research_dossier.get("confirmed_facts", [])),
            "sources": copy.deepcopy(research_dossier.get("sources", [])),
            "target_excerpts": {
                item["locator"].get("locale", "base"): current_article.get("translations", {}).get(
                    item["locator"].get("locale", ""), {},
                )
                for item in audit["targeted_revision_plan"]
                if item.get("locator", {}).get("locale")
            },
        }
        from harness_trace import trace_span
        with trace_span("review.localized_revision", phase="targeted_revision",
                        re_review_dimensions=",".join(failed)):
            patch_response = await revision_call(json.dumps(revision_brief, ensure_ascii=False))
            current_article = apply_localized_revision(current_article, patch_response, failed)
        revision_history.append({
            "round": rounds,
            "failed_dimensions": list(failed),
            "revised_fingerprint": article_review_fingerprint(current_article),
        })
        audit = await judge_article_quality_multi_agent(
            current_article, research_dossier, peer_articles, model_call,
            tools=tools, total_timeout_seconds=total_timeout_seconds,
            per_specialist_model_calls=per_specialist_model_calls,
            per_specialist_tool_calls=per_specialist_tool_calls,
            technical_eligibility=technical_eligibility,
            now=now, history_session=history_session,
            progressive_skills=progressive_skills,
            active_specialists=failed,
            prior_specialist_reports=audit["specialist_reports"],
        )
    audit["revision_rounds"] = rounds
    audit["revision_history"] = revision_history
    return current_article, audit


__all__ = [
    "SPECIALIST_ORDER",
    "SPECIALIST_SPECS",
    "apply_localized_revision",
    "article_review_fingerprint",
    "judge_article_quality",
    "judge_article_quality_multi_agent",
    "orchestrate_multi_agent_review",
    "parse_specialist_action",
]
