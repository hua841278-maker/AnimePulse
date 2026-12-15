"""Read-only review actions and bounded, program-observed evidence records."""

import copy
import json
import math
import re

from agent_contracts import AgentContractError, parse_json_object, validate_quality_judgment
from agent_contracts import DIMENSION_WEIGHTS


_ACTION_ARGUMENT = {
    "search_web": "query", "fetch_url": "url", "find_similar_articles": "topic",
    "get_site_article": "slug", "load_skill": "skill", "finish_review": "judgment",
}
_JUDGMENT_FIELDS = {
    "verdict", "recommended_action", "indexing_value_summary", "required_changes",
    "dimensions", "verification_refs",
}
_CLAIM_FIELDS = {"check_id", "assessment", "source_id", "source_excerpt"}
_CLAIM_ASSESSMENTS = ("supported", "contradicted", "unresolved")
_STATUSES = {"ok", "empty", "not_found", "not_public", "error", "timeout", "pending",
             "stale", "not_observed", "context_too_large"}
_SCOPE_RANK = {"none": 0, "snippet": 1, "partial": 2, "full": 3}
_OBSERVATION_CHARS = 16000
_TOTAL_OBSERVATION_CHARS = 48000
_NULLABLE_METADATA = {
    "title", "snippet", "excerpt", "description", "meta_description", "metaDescription",
}


class ReviewUnavailable(AgentContractError):
    """The controller cannot safely fit or continue a review operation."""


class _ServerReviewTrace(dict):
    """Non-JSON receipt for work actually performed by the server controller.

    dict's deepcopy preserves the type when publication prepares its snapshot.
    """


class _ServerReviewDiagnostic(_ServerReviewTrace):
    """Typed failure receipt, never an AI vote or a publication capability."""


def available_verification_refs(observations):
    """Execution metadata only; a successful fetch is not a verified claim."""
    return [{'observation_id':row['id'],'max_scope':row['scope']}
            for row in (observations or []) if isinstance(row,dict)
            and isinstance(row.get('id'),str) and row['id']
            and row.get('status')=='ok' and row.get('scope') in ('snippet','partial','full')]


def review_action_schema(observations=None, *, claim_check_ids=(), claim_source_ids=()):
    def obj(properties):
        return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
    text = {'type':'string','minLength':1}
    dimension = obj({'score':{'type':'number','minimum':0,'maximum':100},
                     'reason':text,'evidence':{'type':'array','items':text,'minItems':1}})
    ref = obj({'observation_id':text,'claim':text,
               'scope':{'type':'string','enum':['snippet','partial','full']}})
    options=available_verification_refs(observations)
    references={'type':'array','items':ref,'maxItems':0}
    if options:
        references={'type':'array','items':{'anyOf':[
            obj({'observation_id':{'type':'string','enum':[option['observation_id']]},
                 'claim':text,'scope':{'type':'string','enum':[
                     scope for scope in ('snippet','partial','full')
                     if _SCOPE_RANK[scope]<=_SCOPE_RANK[option['max_scope']]]}})
            for option in options]}}
    judgment_fields = {'verdict':{'type':'string','enum':['SHIP','REVIEW','BLOCK']},
        'recommended_action':{'type':'string','enum':['PUBLISH','REVISE','UPDATE_EXISTING','ABANDON']},
        'indexing_value_summary':text,'required_changes':{'type':'array','items':text},
        'dimensions':obj({key:dimension for key in DIMENSION_WEIGHTS}),
        'verification_refs':references}
    if claim_check_ids:
        judgment_fields["claim_checks"] = {
            'type': 'array', 'minItems': len(claim_check_ids), 'maxItems': len(claim_check_ids),
            'items': obj({
                'check_id': {'type': 'string', 'enum': list(claim_check_ids)},
                'assessment': {'type': 'string', 'enum': list(_CLAIM_ASSESSMENTS)},
                'source_id': {'type': 'string', 'enum': ["", *claim_source_ids]},
                'source_excerpt': {'type': 'string', 'maxLength': 320},
            }),
        }
    judgment = obj(judgment_fields)
    return obj({'action':{'type':'string','enum':list(_ACTION_ARGUMENT)},
                'arguments':{'anyOf':[obj({key:{'type':'string','minLength':1,'maxLength':4000}})
                   for key in ('query','url','topic','slug','skill')]+[obj({'judgment':judgment})]},
                'reason':{'type':'string','minLength':1,'maxLength':500}})


def attach_review_trace(article, audit):
    """Mint a receipt only at the server's successful judge boundary."""
    fields = ("review_actions", "verification_refs", "budget_usage", "prompt_version",
              "article_fingerprint", "model_name", "claim_checks", "loaded_skills",
              "specialist_reports", "failed_dimensions", "targeted_revision_plan", "review_mode")
    article["_server_review_trace"] = _ServerReviewTrace(
        {key: copy.deepcopy(audit[key]) for key in fields if key in audit})


def attach_review_diagnostic(article, error):
    """Transfer only a typed server failure; client JSON cannot mint this type."""
    if not isinstance(error, ReviewUnavailable):
        return
    raw = getattr(error, "review_diagnostic", None)
    if not isinstance(raw, dict):
        return
    fields = ("review_actions", "budget_usage", "prompt_version", "article_fingerprint",
              "failure_category", "model_name")
    diagnostic = _ServerReviewDiagnostic({key: copy.deepcopy(raw[key]) for key in fields if key in raw})
    # A failed operation has no completed verification judgment.
    diagnostic["verification_refs"] = []
    article["_server_review_diagnostic"] = diagnostic


def _strict_json(value, active=None):
    """Reject non-JSON Python structures rather than silently coercing them."""
    active = set() if active is None else active
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) not in (dict, list) or id(value) in active:
        raise AgentContractError("review values must be finite, acyclic JSON data")
    active.add(id(value))
    if isinstance(value, dict):
        if any(type(key) is not str for key in value):
            raise AgentContractError("JSON object keys must be strings")
        children = value.values()
    else:
        children = value
    for child in children:
        _strict_json(child, active)
    active.remove(id(value))


def _text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise AgentContractError(f"{name} must be a non-empty string of at most {limit} characters")
    return value


def _reference_shapes(refs):
    if not isinstance(refs, list):
        raise AgentContractError("verification_refs must be a list")
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) != {"observation_id", "claim", "scope"}:
            raise AgentContractError("verification reference requires observation_id, claim, scope only")
        _text(ref["observation_id"], "observation_id", 200)
        _text(ref["claim"], "claim", 4000)
        if not isinstance(ref["scope"], str) or ref["scope"] not in {"snippet", "partial", "full"}:
            raise AgentContractError("verification scope must be snippet, partial, or full")


def parse_review_action(payload):
    """Validate one exact action envelope; preserve the unnormalized judgment."""
    if not isinstance(payload, str):
        _strict_json(payload)
    data = parse_json_object(payload)
    _strict_json(data)
    if set(data) != {"action", "arguments", "reason"}:
        raise AgentContractError("$: requires exactly action, arguments, reason; reason belongs at top level, not arguments/judgment")
    name = _text(data["action"], "action", 80)
    if name not in _ACTION_ARGUMENT:
        raise AgentContractError("unknown review action")
    _text(data["reason"], "reason", 500)
    key = _ACTION_ARGUMENT[name]
    arguments = data["arguments"]
    if not isinstance(arguments, dict) or set(arguments) != {key}:
        raise AgentContractError(f"arguments must contain only {key}")
    if name == "finish_review":
        judgment = arguments[key]
        if not isinstance(judgment, dict) or set(judgment) - {"claim_checks"} != _JUDGMENT_FIELDS:
            raise AgentContractError("arguments.judgment: exactly verdict,recommended_action,indexing_value_summary,required_changes,dimensions,verification_refs; verification_refs is a sibling of dimensions, reason belongs at top level")
        validate_quality_judgment(judgment)
        _reference_shapes(judgment["verification_refs"])
    else:
        _text(arguments[key], key, 4000)
    return copy.deepcopy(data)


def _serialized(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _public_fields(value, fields):
    if not isinstance(value, dict):
        raise AgentContractError("tool record must be an object")
    result = {}
    for key in fields:
        if key in value:
            if value[key] is None and key in _NULLABLE_METADATA:
                continue
            if not isinstance(value[key], str):
                raise AgentContractError("public tool fields must be strings")
            result[key] = value[key]
    return result


def _site_result(value):
    from agent_prompts import public_article_snapshot
    if not isinstance(value, dict):
        raise AgentContractError("site article must be an object")
    snapshot = public_article_snapshot(value)
    public = _public_fields(snapshot, (
        "slug", "title", "content", "excerpt", "description", "meta_description", "metaDescription",
        "date", "category",
    ))
    if "translations" in snapshot:
        public["translations"] = {
            language: _public_fields(translation, tuple(translation))
            for language, translation in snapshot["translations"].items()
        }
    return public


def _body_present(name, result):
    if name == "fetch_url":
        return bool(result.get("text", "").strip())
    if result.get("content", "").strip():
        return True
    return any(translation.get(key, "").strip()
               for translation in result.get("translations", {}).values()
               for key in ("html", "html_content", "content", "body"))


def _text_leaves(value):
    for key, child in value.items():
        if isinstance(child, dict):
            yield from _text_leaves(child)
        elif isinstance(child, str) and child and key not in {"url", "final_url", "slug"}:
            yield len(child), value, key


def make_observation(action, raw, observation_id, remaining_chars):
    """Build a safe record, preserving requested identity before trimming results.

    raw may be a normal tool value, an exception, or a controller status envelope
    {"status": ..., "result": ...}. A conservative truncated=True from an adapter
    may lower scope; no tool-provided visited/scope flag can raise it.
    """
    action = parse_review_action(action)
    if action["action"] == "finish_review":
        raise AgentContractError("terminal actions are not tool observations")
    _text(observation_id, "observation_id", 200)
    if type(remaining_chars) is not int or remaining_chars < 0:
        raise ReviewUnavailable("observation budget must be a non-negative integer")
    limit = min(remaining_chars, _OBSERVATION_CHARS, _TOTAL_OBSERVATION_CHARS)
    obs = {"id": observation_id, **action, "status": "pending", "result": None,
           "scope": "none", "truncated": False}
    # Reserve the longest fixed state labels so a pending preflight is sufficient.
    minimum = dict(obs, status=max(_STATUSES, key=len), scope="partial")
    if len(_serialized(minimum)) > limit:
        raise ReviewUnavailable("insufficient observation budget for source identity and status")
    status, result, already_truncated = "ok", raw, False
    if isinstance(raw, BaseException):
        status = "timeout" if isinstance(raw, TimeoutError) else "error"
    else:
        try:
            _strict_json(raw)
            if isinstance(raw, dict):
                already_truncated = raw.get("truncated") is True
                if "status" in raw:
                    status = raw["status"]
                    if not isinstance(status, str) or status not in _STATUSES:
                        status = "error"
                    result = raw.get("result")
                elif "error" in raw:
                    status = "error"
        except (AgentContractError, RecursionError):
            status = "error"
    obs["status"] = status
    if status != "ok":
        return obs
    name = action["action"]
    try:
        if name == "load_skill":
            public = _public_fields(
                result or {}, ("name", "version", "trigger_description", "instructions"),
            )
            if isinstance((result or {}).get("output_schema"), dict):
                _strict_json(result["output_schema"])
                public["output_schema"] = copy.deepcopy(result["output_schema"])
            if not public.get("name", "").strip() or not public.get("instructions", "").strip():
                obs["status"] = "not_found"
                obs["result"] = None
                return obs
            obs.update(result=public, scope="none", truncated=already_truncated)
        elif name in {"search_web", "find_similar_articles"}:
            fields = (("url", "title", "snippet") if name == "search_web" else
                      ("slug", "title", "excerpt", "date", "category"))
            if result is None:
                result = []
            if not isinstance(result, list):
                raise AgentContractError("discovery tool result must be a list")
            public = [_public_fields(row, fields) for row in result]
            identity = "url" if name == "search_web" else "slug"
            public = [row for row in public if row.get(identity, "").strip()]
            scope = "snippet" if public else "none"
            if scope == "none":
                obs["status"] = "empty"
            obs.update(result=public, scope=scope, truncated=already_truncated)
        else:
            fields = ("url", "final_url", "title", "text", "html_excerpt") if name == "fetch_url" else (
                "slug", "title", "content", "excerpt", "description", "meta_description")
            public = (_public_fields(result or {}, fields) if name == "fetch_url"
                      else _site_result(result or {}))
            scope = "full" if _body_present(name, public) else "none"
            if scope == "none":
                obs["status"] = "empty"
            obs.update(result=public, scope=scope, truncated=already_truncated)
    except AgentContractError:
        obs["status"] = "error"
        return obs
    if already_truncated and obs["scope"] == "full":
        obs["scope"] = "partial"
    if len(_serialized(obs)) <= limit:
        return obs
    obs["truncated"] = True
    if obs["scope"] == "full":
        obs["scope"] = "partial"
    records = obs["result"] if isinstance(obs["result"], list) else [obs["result"]]
    # Trim text/title first. Source identifiers are never shortened into fake URLs.
    while len(_serialized(obs)) > limit:
        leaves = [leaf for row in records for leaf in _text_leaves(row)]
        if leaves:
            _, row, key = max(leaves, key=lambda entry: entry[0])
            excess = len(_serialized(obs)) - limit
            row[key] = row[key][:max(0, len(row[key]) - max(1, excess // 2))]
            continue
        if isinstance(obs["result"], list) and records:
            records.pop()
        elif isinstance(obs["result"], dict) and obs["result"]:
            obs["result"].pop(next(iter(obs["result"])))
        else:
            raise ReviewUnavailable("insufficient observation result budget")
    if not obs["result"]:
        obs["scope"] = "none"
    elif name in {"fetch_url", "get_site_article"} and not _body_present(name, obs["result"]):
        obs["scope"] = "none"
    return obs


def validate_verification_refs(refs, observations):
    """Validate provenance and scope, not claim semantics or keyword similarity."""
    _strict_json(refs)
    _reference_shapes(refs)
    by_id = {}
    for observation in observations:
        identity = observation.get("id")
        if identity in by_id:
            raise AgentContractError("duplicate observation identity")
        by_id[identity] = observation
    for ref in refs:
        observed = by_id.get(ref["observation_id"])
        if not observed or observed.get("status") != "ok":
            raise AgentContractError("verification reference requires a successful actual observation")
        available = _SCOPE_RANK.get(observed.get("scope"), 0)
        if _SCOPE_RANK[ref["scope"]] > available:
            raise AgentContractError("verification reference exceeds observation scope")
    return copy.deepcopy(refs)


_RANKING_SCOPE_PHRASE = re.compile(
    r"\b(?:annual|yearly|seasonal|anime of the season(?: \(aots\))?|"
    r"(?:spring|summer|fall|autumn|winter)(?: 20[0-9]{2})?)"
    r"(?:[ -]+(?:anime|weighted|overall|final|global|and|or|the|annual|yearly|seasonal)){0,4}[ -]+rankings?\b|"
    r"(?:全年|年度|当季|本季|季度|年間|今季)(?:动画|動漫|动漫|番剧|作品|综合)?(?:排名|榜单|榜單|排行榜|ランキング)|"
    r"(?:연간|분기)\s*(?:애니(?:메이션)?\s*)?(?:순위|랭킹)", re.I,
)
_ANNUAL_RANKING = re.compile(r"\b(?:annual|yearly)\b|全年|年度|年間|연간", re.I)
_SEASONAL_RANKING = re.compile(
    r"\b(?:seasonal|season|spring|summer|fall|autumn|winter)\b|当季|本季|季度|今季|분기", re.I,
)


def _ranking_periods(text):
    phrases = _RANKING_SCOPE_PHRASE.findall(text)
    return {period for period, pattern in (("annual", _ANNUAL_RANKING), ("seasonal", _SEASONAL_RANKING))
            if any(pattern.search(phrase) for phrase in phrases)}


def _ranking_period_conflicts(draft, body, excerpt):
    """Check only a clear period mismatch for the same percentage; leave other facts to the editor."""
    from agent_prompts import _percentages

    periods = _ranking_periods(draft)
    percentages = _percentages(draft)
    if len(periods) != 1 or len(percentages) != 1 or not percentages <= _percentages(excerpt):
        return False
    if body.count(excerpt) != 1:
        return False
    sentence = next((part for part in re.split(r"(?<=[。！？!?;；])\s*|(?<=\.)\s+", body)
                     if excerpt in part), "")
    other = _ranking_periods(sentence)
    return len(other) == 1 and periods != other


def validate_claim_checks(judgment, targets, sources, *, follow_up_required):
    """Validate claim coverage, source provenance and narrow, clear contradictions."""
    import unicodedata
    from agent_prompts import has_exact_schedule_passage, review_source_identity, supplied_review_urls

    def normalized(text):
        return " ".join(unicodedata.normalize("NFKC", text).split())

    rows = judgment.get("claim_checks", [])
    if not isinstance(rows, list) or len(rows) != len(targets):
        raise AgentContractError("Report one claim check for each target, and no others.")
    expected = {row["id"]: row for row in targets}
    prior_urls = supplied_review_urls(sources)
    verified = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != _CLAIM_FIELDS:
            raise AgentContractError("Each claim check requires check_id, assessment, source_id and source_excerpt.")
        check_id = row["check_id"]
        target = expected.pop(check_id, None) if isinstance(check_id, str) else None
        if target is None or row["assessment"] not in _CLAIM_ASSESSMENTS:
            raise AgentContractError("Use each provided check_id once with a valid assessment.")
        source_id, excerpt = row["source_id"], row["source_excerpt"]
        if not isinstance(source_id, str) or not isinstance(excerpt, str) or len(excerpt) > 320:
            raise AgentContractError("Use a listed body source and an excerpt no longer than 320 characters.")
        assessment = row["assessment"]
        source = sources.get(source_id)
        if assessment == "unresolved":
            if source_id or excerpt:
                raise AgentContractError("An unresolved check must not claim supporting evidence.")
            if target.get("follow_up") and follow_up_required:
                raise AgentContractError("Use a targeted official follow-up before finishing an unresolved current schedule claim.")
        elif (not source or len(normalized(excerpt)) < 8
              or normalized(excerpt) not in normalized(source["text"])):
            raise AgentContractError("The excerpt must be copied from the listed source body, not a snippet or memory.")
        if target.get("follow_up") and source and review_source_identity(source["url"]) in prior_urls:
            if assessment == "supported":
                raise AgentContractError("An old notice alone cannot support a current claim that no date was announced.")
            if not has_exact_schedule_passage(normalized(excerpt)):
                raise AgentContractError("The cited passage gives no exact release date for this claim. "
                                         "Search for a later official date and read its body if possible; otherwise report unresolved.")
        if assessment == "supported" and target.get("elapsed_preview_date"):
            raise AgentContractError("The stated schedule has passed. An old notice cannot support 'upcoming' or prove the event happened.")
        if (assessment == "supported" and check_id == "statistic"
                and _ranking_period_conflicts(target["excerpt"], normalized(source["text"]), normalized(excerpt))):
            raise AgentContractError("The cited percentage refers to a different ranking period (seasonal vs annual). Do not silently correct the draft.")
        if judgment["verdict"] == "SHIP" and assessment != "supported":
            raise AgentContractError("Do not return SHIP with a contradicted or unresolved material claim.")
        verified.append({**row, "excerpt": target["excerpt"],
                         "source_url": source["url"] if source else ""})
    return verified
