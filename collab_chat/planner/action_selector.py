import json
from typing import List

from google.adk.tools import FunctionTool

from collab_chat.action_registry.registry_loader import registry


def _matches_issue_type(action_issue_types: List[str], issue_type: str) -> bool:
    if not issue_type:
        return False
    issue_key = issue_type.strip().lower()
    return any((it or "").strip().lower() == issue_key for it in (action_issue_types or []))


def _action_selector(product: str, issue_type: str, recommended_action_id: str = "") -> str:
    """
    Strict selector: no fuzzy matching or heuristic ranking.
    - Uses recommended_action_id when provided (planner-led execution).
    - Otherwise, uses exact issue_type equality match.
    - If multiple exact matches exist, returns ambiguous_action_match.
    """
    actions = registry.get_actions_by_product(product)
    if not actions:
        return json.dumps(
            {
                "status": "no_actions_found",
                "message": f"No actions found for product {product}.",
            }
        )

    if recommended_action_id:
        action = registry.get_action(recommended_action_id)
        if not action or action.product.lower() != product.lower():
            return json.dumps(
                {
                    "status": "no_matching_action",
                    "message": (
                        f"Planner recommended action '{recommended_action_id}' does not belong to product '{product}'."
                    ),
                }
            )
        if issue_type and not _matches_issue_type(action.issue_types, issue_type):
            # Planner recommendation is authoritative if action belongs to product.
            # Keep deterministic behavior while surfacing a warning for taxonomy drift.
            return json.dumps(
                {
                    "status": "success",
                    "selected_action": action.model_dump(),
                    "selection_warning": (
                        f"Planner-recommended action '{recommended_action_id}' was accepted even though "
                        f"issue type '{issue_type}' is not listed in action.issue_types."
                    ),
                }
            )
        return json.dumps({"status": "success", "selected_action": action.model_dump()})

    exact_matches = [a for a in actions if _matches_issue_type(a.issue_types, issue_type)]
    if len(exact_matches) == 1:
        return json.dumps({"status": "success", "selected_action": exact_matches[0].model_dump()})

    if len(exact_matches) > 1:
        return json.dumps(
            {
                "status": "ambiguous_action_match",
                "message": (
                    f"Multiple actions match product '{product}' and issue type '{issue_type}'. "
                    "Provide planner recommended_action_id."
                ),
                "candidate_action_ids": [a.action_id for a in exact_matches],
            }
        )

    return json.dumps(
        {
            "status": "no_matching_action",
            "message": f"Actions exist for {product}, but none matched issue type '{issue_type}'.",
        }
    )


action_selector = FunctionTool(func=_action_selector)
