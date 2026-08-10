import os
import re
import json
from typing import List, Dict, Any, Tuple, Optional
from vertexai.generative_models import GenerativeModel

from collab_chat.action_registry.registry_loader import registry
from collab_chat.action_registry.models import ActionDefinition

# --------------------------------------------------------------------------------------
# LLM Vertex Support
# --------------------------------------------------------------------------------------
GENAI_AVAILABLE = True
GENAI_MODEL = os.getenv("VERTEX_MODEL_NAME", "gemini-2.5-flash")
PLAN_CONF_THRESHOLD = 0.6


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except Exception:
        return default


def _planner_token_limits() -> Tuple[int, int]:
    """
    Planner-specific token caps:
    - `VERTEX_MAX_OUTPUT_TOKENS` can be set high for long responses (for example 80000).
    - Clamp to a safe upper bound because model/service limits vary.
    """
    requested = _int_env("VERTEX_MAX_OUTPUT_TOKENS", 8192)
    if requested < 512:
        requested = 512
    # Keep under a practical upper ceiling for stable execution.
    requested = min(requested, 65536)

    step_extract_tokens = min(8192, requested)
    step_map_tokens = requested
    return step_extract_tokens, step_map_tokens

def _safe_json_extract(s: str) -> Any:
    s = (s or "").strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except Exception:
        pass

    m = re.search(r"\[.*\]", s, flags=re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass

    m = re.search(r"\{.*\}", s, flags=re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass

    return {}

def _extract_steps_from_llm(user_text: str, sop_snippets: List[str]) -> List[str]:
    if not GENAI_AVAILABLE:
        return []

    joined_sops = "\n\n".join([f"- {s}" for s in sop_snippets if s])

    system = (
        "You are a remediation step extractor for a Collaboration Support Copilot.\n"
        "Given a user request and some SOP text, you must infer the MINIMAL ordered steps\n"
        "needed to resolve the issue, expressed as concise imperative labels.\n\n"
        "RULES:\n"
        "- Steps must be high-level, not tied to any specific tool or function name.\n"
        "- Do not talk about JSON, code, or internal implementation.\n"
        "- Return ONLY compact JSON with keys: steps (array of strings), rationale (string), confidence (0..1).\n"
    )

    user = f"""
            User request:
            \"\"\"{user_text}\"\"\"

            SOP snippets:
            {joined_sops or "(none provided)"}

            Now decide the minimal ordered steps to resolve the issue.

            Return ONLY JSON of the form:
            {{"steps": ["<step1>", "<step2>"], "rationale": "<why>", "confidence": 0.8}}
            """

    try:
        step_extract_tokens, _ = _planner_token_limits()
        model = GenerativeModel(GENAI_MODEL)
        resp = model.generate_content(
            system + "\n\n" + user,
            generation_config={
                "temperature": 0.2,
                "max_output_tokens": step_extract_tokens,
                "response_mime_type": "application/json",
            },
        )
        text = getattr(resp, "text", "") or ""
        
        data = _safe_json_extract(text)
        if isinstance(data, dict) and isinstance(data.get("steps"), list):
            steps = [str(s).strip() for s in data["steps"] if str(s).strip()]
            return steps
        return []
    except Exception as e:
        print(f"Error extracting steps from LLM: {e}")
        return []

def _llm_map_steps_to_actions(
    step_texts: List[str],
    actions: List[ActionDefinition],
    min_confidence: float = 0.6,
) -> Optional[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """
    Use the LLM to semantically map SOP step labels to registry actions.
    If the LLM fails, we fail deterministically without heuristic fallback guessing.
    """
    if not (GENAI_AVAILABLE and step_texts and actions):
        return None

    action_summaries = [
        {
            "action_id": a.action_id,
            "description": a.description,
            "product": a.product,
            "issue_types": a.issue_types
        }
        for a in actions
    ]

    if not action_summaries:
        return None

    system = (
        "You are mapping SOP steps to automation actions in an IT collaboration support platform.\n"
        "Each action has an action_id, product, description, and applicable issue_types.\n"
        "For each step text, choose AT MOST ONE best matching action_id, or null if no action fits.\n"
        "Do not invent action_ids.\n"
        "Return ONLY JSON:\n"
        "[\n"
        '  {"step": "<step text>", "action_id": "<action_id or null>", "confidence": 0.0-1.0}\n'
        "]"
    )

    user = json.dumps({"steps": step_texts, "actions": action_summaries}, indent=2)

    try:
        _, step_map_tokens = _planner_token_limits()
        model = GenerativeModel(GENAI_MODEL)
        resp = model.generate_content(
            system + "\n\nUSER:\n" + user,
            generation_config={
                "temperature": 0.1,
                "max_output_tokens": step_map_tokens,
                "response_mime_type": "application/json",
            },
        )
        raw_text = getattr(resp, "text", "") or ""
        data = _safe_json_extract(raw_text)
    except Exception as e:
        print(f"Error mapping steps using LLM: {e}")
        return None

    if isinstance(data, dict) and isinstance(data.get("mappings"), list):
        entries = data["mappings"]
    elif isinstance(data, list):
        entries = data
    else:
        return None

    registry_by_id = {a.action_id: a for a in actions}
    mapped: List[Dict[str, Any]] = []
    unmapped: List[Dict[str, Any]] = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        step = entry.get("step")
        aid = entry.get("action_id")
        try:
            conf = float(entry.get("confidence", 0.0) or 0.0)
        except Exception:
            conf = 0.0

        if not step:
            continue

        if aid and aid in registry_by_id and conf >= min_confidence:
            mapped.append({
                "action_id": aid,
                "score": conf,
                "source": "llm",
                "step_text": step
            })
        else:
            unmapped.append({
                "name": step,
                "reason": "no matching action or low confidence",
                "confidence": conf,
            })

    if not mapped:
        return None

    return mapped, unmapped

def _dedupe_mapped_actions(mapped: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_key = {}
    order: List[str] = []

    for m in mapped:
        key = m.get("action_id")
        if not key:
            continue
            
        if key not in by_key:
            by_key[key] = m
            order.append(key)
        else:
            prev = by_key[key]
            prev_score = prev.get("score", 0.0)
            new_score = m.get("score", 0.0)
            if new_score > prev_score:
                by_key[key] = m

    return [by_key[k] for k in order]

def _dedupe_str_list(values: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for value in values:
        s = (value or "").strip()
        if not s or s in seen:
            continue
        seen.add(s)
        ordered.append(s)
    return ordered


def _normalize_issue_key(value: str) -> str:
    return (value or "").strip().lower()


def _pick_canonical_issue(pool: List[str], candidate: str) -> Optional[str]:
    needle = _normalize_issue_key(candidate)
    if not needle:
        return None
    for item in pool:
        if _normalize_issue_key(item) == needle:
            return item
    return None


def _resolve_canonical_issue_type(
    *,
    sop_payloads: List[Dict[str, Any]],
    sop_issue_types: List[str],
    selected_action: Optional[ActionDefinition],
    actions: List[ActionDefinition],
) -> Tuple[Optional[str], List[str], str]:
    """
    Select issue_type deterministically from predefined canonical lists.

    Priority:
    1) Explicit user-requested issue_type when SOP marks it matched.
    2) Intersection of selected action issue_types with canonical pool.
    3) First selected action issue_type.
    4) First canonical pool item.
    """
    canonical_pool = _dedupe_str_list(sop_issue_types)
    if not canonical_pool:
        canonical_pool = _dedupe_str_list(
            [it for a in actions for it in (a.issue_types or []) if isinstance(it, str) and it.strip()]
        )

    # 1) Explicit matched issue type from SOP retriever context.
    for payload in sop_payloads:
        if not isinstance(payload, dict):
            continue
        if payload.get("issue_type_matched") is True:
            requested = str(payload.get("requested_issue_type") or "").strip()
            matched = _pick_canonical_issue(canonical_pool, requested)
            if matched:
                return matched, canonical_pool, "requested_issue_type_matched"

    # 2) Contextual intersection with selected action support.
    if selected_action and selected_action.issue_types:
        for candidate in canonical_pool:
            if any(_normalize_issue_key(candidate) == _normalize_issue_key(it) for it in selected_action.issue_types):
                return candidate, canonical_pool, "selected_action_intersection"

    # 3) Fallback to first selected action type.
    if selected_action and selected_action.issue_types:
        first_action_issue = str(selected_action.issue_types[0]).strip()
        if first_action_issue:
            # Keep pool enriched so issue_type always remains predefined.
            if not _pick_canonical_issue(canonical_pool, first_action_issue):
                canonical_pool = _dedupe_str_list(canonical_pool + [first_action_issue])
            return first_action_issue, canonical_pool, "selected_action_primary"

    # 4) Last deterministic fallback.
    if canonical_pool:
        return canonical_pool[0], canonical_pool, "canonical_pool_fallback"

    return None, [], "none"


def _filter_actions_by_products(
    actions: List[ActionDefinition],
    sop_products: List[str],
) -> List[ActionDefinition]:
    if not sop_products:
        return actions
    product_keys = {p.strip().lower() for p in sop_products if isinstance(p, str) and p.strip()}
    if not product_keys:
        return actions
    filtered = [a for a in actions if (a.product or "").strip().lower() in product_keys]
    return filtered or actions


def _parse_sop_payloads(sop_texts: List[str]) -> List[Dict[str, Any]]:
    payloads: List[Dict[str, Any]] = []
    for raw in sop_texts:
        if not isinstance(raw, str) or not raw.strip():
            continue
        data = _safe_json_extract(raw)
        if isinstance(data, dict) and data:
            payloads.append(data)
    return payloads

def _extract_steps_from_sop_payloads(sop_payloads: List[Dict[str, Any]]) -> List[str]:
    steps: List[str] = []
    for payload in sop_payloads:
        for step in payload.get("resolution_steps", []) or []:
            if isinstance(step, str) and step.strip():
                steps.append(step.strip())

        decision_tree = payload.get("decision_tree", {}) or {}
        if isinstance(decision_tree, dict):
            for _, branch in decision_tree.items():
                if not isinstance(branch, dict):
                    continue
                branch_steps = branch.get("steps", [])
                if isinstance(branch_steps, list):
                    for step in branch_steps:
                        if isinstance(step, str) and step.strip():
                            steps.append(step.strip())
                action_hint = branch.get("action")
                if isinstance(action_hint, str) and action_hint.strip():
                    steps.append(action_hint.strip())

    return _dedupe_str_list(steps)

def _first_missing_input_question(
    missing_inputs: List[str],
    required_questions: List[str],
) -> Optional[str]:
    if not missing_inputs:
        return None

    input_to_question = {
        "target_email": "What is the user's email address?",
        "target_user_id": "Which user account should I validate in OneDrive (email/UPN)?",
        "target_upn": "What is the user's UPN?",
        "target_host": "Which registered Windows endpoint should I run diagnostics on?",
        "expected_entra_group_name": "What is the expected Entra access group name?",
        "workspace_name": "Which Slack workspace is this for?",
        "channel_name": "What channel name do you want to use?",
        "channel_visibility": "Should the channel be public or private?",
        "creator_email": "What is the creator/requester email address?",
        "channel_id": "What is the Slack channel ID?",
        "workflow_issue_subtype": "Is this an access delay issue or a workflow creation/publish issue?",
        "meeting_id": "What is the Webex meeting ID or meeting link?",
        "webex_site": "Which Webex site or org is affected?",
        "organizer_email": "What is the organizer or mailbox email?",
        "recording_id": "What is the recording ID (if known)?",
        "issue_subtype": "Which issue subtype best matches your Webex issue?",
        "host_email": "What is the host email address?",
        "slack_user_email": "What is the Slack user email linked to this issue?",
    }

    for key in missing_inputs:
        if key in input_to_question:
            return input_to_question[key]

    if required_questions:
        return required_questions[0]
    return f"Please provide: {missing_inputs[0]}"

def _assess_local_vs_system(selected_action: Optional[ActionDefinition]) -> str:
    if not selected_action:
        return "unknown"
    execution_type = (selected_action.execution_type or "").lower()
    integration_target = (selected_action.integration_target or "").lower()

    if execution_type in {"guided_manual"}:
        return "local_user_guidance"
    if execution_type in {"hybrid"}:
        return "hybrid_local_and_system"
    if (
        "graph" in execution_type
        or "slack_api" in execution_type
        or "sfs_adapter" in execution_type
        or "webex_api" in execution_type
    ):
        return "system_api_execution"
    if (
        "slack_api" in integration_target
        or "entra_id" in integration_target
        or "microsoft_graph" in integration_target
        or "sfs_adapter" in integration_target
        or "webex_api" in integration_target
        or integration_target == "sfs"
    ):
        return "system_api_execution"
    return "unknown"

def _propose_plan(
    user_text: str,
    ctx_vars: Optional[List[str]] = None,
    sop_texts: Optional[List[str]] = None,
) -> str:
    """
    Dynamic, multi-step plan builder for Collaboration Support.
    Takes user text and SOPs to produce a JSON plan describing steps and automated actions to take.
    """
    actions = registry.get_all_actions()
    sop_texts = sop_texts or []
    ctx_vars = ctx_vars or []
    sop_payloads = _parse_sop_payloads(sop_texts)

    sop_required_questions = _dedupe_str_list([
        q for payload in sop_payloads for q in (payload.get("required_questions", []) or []) if isinstance(q, str)
    ])
    sop_root_causes = _dedupe_str_list([
        c for payload in sop_payloads for c in (payload.get("root_cause_patterns", []) or []) if isinstance(c, str)
    ])
    sop_escalation_conditions = _dedupe_str_list([
        c for payload in sop_payloads for c in (payload.get("escalation_conditions", []) or []) if isinstance(c, str)
    ])
    sop_action_candidates = _dedupe_str_list([
        c for payload in sop_payloads for c in (payload.get("action_candidates", []) or []) if isinstance(c, str)
    ])
    sop_issue_types = _dedupe_str_list([
        it for payload in sop_payloads for it in (payload.get("issue_types", []) or []) if isinstance(it, str)
    ])
    sop_products = _dedupe_str_list([
        p.get("product", "") for p in sop_payloads if isinstance(p.get("product"), str)
    ])
    actions = _filter_actions_by_products(actions, sop_products)
    sop_flow_groups = _dedupe_str_list([
        fg for payload in sop_payloads for fg in (payload.get("supported_flow_groups", []) or []) if isinstance(fg, str)
    ])
    sop_verification_expectations: Dict[str, Any] = {}
    for payload in sop_payloads:
        exp = payload.get("verification_expectations")
        if isinstance(exp, dict):
            sop_verification_expectations.update(exp)

    if not user_text and not sop_texts:
        return json.dumps({
            "status": "no_match",
            "plan": {
                "required_inputs": [],
                "preconditions": [],
                "tool_sequence": [],
                "unmapped": [],
                "can_execute_fully": False,
                "must_validate_preconditions": True,
                "confidence": 0.0,
            }
        })
    
    sop_based_steps = _extract_steps_from_sop_payloads(sop_payloads)
    if sop_based_steps:
        step_texts = sop_based_steps
    elif sop_texts:
        step_texts = [s for s in sop_texts if isinstance(s, str) and s.strip()]
    else:
        step_texts = _extract_steps_from_llm(user_text, sop_texts)

    if not step_texts:
        return json.dumps({
            "status": "llm_error_steps",
            "plan": {
                "required_inputs": [],
                "preconditions": [],
                "tool_sequence": [],
                "unmapped": [],
                "can_execute_fully": False,
                "must_validate_preconditions": True,
                "confidence": 0.0,
            }
        })

    # Force Vertex reasoning - NO fuzzy fallback
    llm_result = _llm_map_steps_to_actions(step_texts, actions)

    if llm_result is not None:
        mapped, unmapped = llm_result
    else:
        return json.dumps({
            "status": "llm_error_mapping",
            "plan": {
                "required_inputs": [],
                "preconditions": [],
                "tool_sequence": [],
                "unmapped": [{"name": s, "reason": "mapping failed"} for s in step_texts],
                "can_execute_fully": False,
                "must_validate_preconditions": True,
                "confidence": 0.0,
            }
        })

    mapped = _dedupe_mapped_actions(mapped)

    inputs: set = set()
    preconds: set = set()
    mapped_action_ids: List[str] = []
    for m in mapped:
        act = registry.get_action(m["action_id"])
        if act:
            mapped_action_ids.append(act.action_id)
            inputs |= set(act.required_inputs)
            preconds |= set(act.preconditions)

    available_ctx = set(ctx_vars or [])
    # Context aliases to reduce unnecessary follow-up loops.
    if "target_email" in available_ctx or "target_upn" in available_ctx:
        available_ctx.add("target_user_id")
    if "allowed_hosts" in available_ctx:
        available_ctx.add("target_host")
    if "ENDPOINT_WINRM_HOST" in os.environ and os.environ.get("ENDPOINT_WINRM_HOST"):
        available_ctx.add("target_host")

    missing = sorted([v for v in inputs if v not in available_ctx])

    confidence = 0.0
    if mapped:
        scores = [m.get("score", 0.0) for m in mapped]
        if scores:
            confidence = sum(scores) / len(scores)

    mapping_source = "llm" if mapped else None

    low_confidence = confidence < PLAN_CONF_THRESHOLD
    selected_action = None
    if mapped_action_ids:
        # Deterministic readiness-first selection:
        # prefer the first mapped action whose required inputs are already present.
        for aid in mapped_action_ids:
            candidate = registry.get_action(aid)
            if not candidate:
                continue
            required = {ri for ri in (candidate.required_inputs or []) if isinstance(ri, str) and ri.strip()}
            if required.issubset(available_ctx):
                selected_action = candidate
                break
        if selected_action is None:
            selected_action = registry.get_action(mapped_action_ids[0])
    selected_action_payload = selected_action.model_dump() if selected_action else None
    candidate_actions = _dedupe_str_list(mapped_action_ids + sop_action_candidates)
    selected_issue_type, canonical_issue_types, issue_type_source = _resolve_canonical_issue_type(
        sop_payloads=sop_payloads,
        sop_issue_types=sop_issue_types,
        selected_action=selected_action,
        actions=actions,
    )
    verification_approach = (
        sop_verification_expectations.get(selected_issue_type)
        if selected_issue_type and isinstance(sop_verification_expectations, dict)
        else None
    )
    next_question = _first_missing_input_question(missing, sop_required_questions)

    plan = {
        "product": selected_action.product if selected_action else (sop_products[0] if sop_products else None),
        "flow_group": selected_action.flow_group if selected_action else (sop_flow_groups[0] if sop_flow_groups else None),
        "issue_type": selected_issue_type,
        "issue_type_source": issue_type_source,
        "canonical_issue_types": canonical_issue_types,
        "probable_root_causes": sop_root_causes[:5],
        "required_inputs": missing,
        "missing_information": missing,
        "next_question": next_question,
        "preconditions": sorted(preconds),
        "preconditions_source": "planner",
        "recommended_steps": step_texts,
        "candidate_actions": candidate_actions,
        "selected_action": selected_action_payload,
        "tool_sequence": [
            {"action_id": m["action_id"], "score": m.get("score", 0.0), "step_text": m.get("step_text")} for m in mapped
        ],
        "local_system_assessment": _assess_local_vs_system(selected_action),
        "escalation_conditions": sop_escalation_conditions,
        "verification_approach": verification_approach or sop_verification_expectations,
        "unmapped": unmapped,
        "can_execute_fully": (len(unmapped) == 0 and len(mapped) > 0 and not low_confidence),
        "must_validate_preconditions": True,
        "confidence": confidence,
        "low_confidence": low_confidence,
        "mapping_source": mapping_source
    }

    status = "ok" if (mapped or unmapped) else "no_match"
    return json.dumps({"status": status, "plan": plan})

from google.adk.tools import FunctionTool
propose_plan = FunctionTool(func=_propose_plan)
