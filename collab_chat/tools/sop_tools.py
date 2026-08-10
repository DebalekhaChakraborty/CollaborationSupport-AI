import os
import json
from google.adk.tools import FunctionTool
from typing import Dict, Any, List

def get_knowledge_dir() -> str:
    """Returns the path to the local knowledge base directory."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "knowledge")

def _get_supported_use_cases() -> str:
    """
    Returns a list of supported products and issue types from the knowledge base.
    Useful for understanding what capabilities the agent has.
    """
    products_dir = os.path.join(get_knowledge_dir(), "products")
    if not os.path.exists(products_dir):
        return json.dumps([])
    
    use_cases = []
    for filename in os.listdir(products_dir):
        if filename.endswith(".json"):
            try:
                with open(os.path.join(products_dir, filename), "r") as f:
                    data = json.load(f)
                    use_cases.append({
                        "product": data.get("product"),
                        "issue_types": data.get("issue_types", []),
                        "trigger_phrases": data.get("trigger_phrases", [])
                    })
            except:
                continue
    return json.dumps(use_cases)

def _sop_retriever(product: str, issue_type: str = "") -> str:
    """
    Retrieves the Standard Operating Procedure (SOP) for a specific product and issue.
    
    Args:
        product: The product name (e.g., SharePoint, OneDrive, Slack, SFS)
        issue_type: The specific issue type (optional).
        
    Returns:
        JSON string representing the SOP's required questions, decision tree, and resolution steps.
    """
    products_dir = os.path.join(get_knowledge_dir(), "products")
    if not os.path.exists(products_dir):
        return json.dumps({"error": "Knowledge base not found"})
        
    def _normalize(s: str) -> str:
        return "".join(ch for ch in (s or "").strip().lower() if ch.isalnum())

    def _canonical_product(requested: str, available_products: List[str]) -> str:
        requested_raw = (requested or "").strip().lower()
        requested_norm = _normalize(requested_raw)
        if not requested_raw and available_products:
            return available_products[0]

        aliases = {
            "onedrive": ["onedrive", "onedrivesync", "msonedrive"],
            "sharepoint": ["sharepoint", "spo", "sharepointonline"],
            "slack": ["slack", "slackworkspace"],
            "sfs": ["sfs", "nas", "sharedrive", "sharedfolder", "fileshare"],
            "webex": ["webex", "webexmeetings", "webexmeeting"],
            "teams": ["teams", "msteams", "microsoftteams"],
        }

        # Exact normalized product match
        by_norm = {_normalize(p): p for p in available_products}
        if requested_norm in by_norm:
            return by_norm[requested_norm]

        # Deterministic alias/product-substring mapping
        for canonical, alias_values in aliases.items():
            if canonical in requested_norm or any(alias in requested_norm for alias in alias_values):
                for p in available_products:
                    if canonical in _normalize(p):
                        return p

        # As a safe fallback, if request string contains an available product token
        for p in available_products:
            pn = _normalize(p)
            if pn and pn in requested_norm:
                return p
        return ""

    # Load all product payloads first.
    product_payloads: List[Dict[str, Any]] = []
    for filename in os.listdir(products_dir):
        if not filename.endswith(".json"):
            continue
        path = os.path.join(products_dir, filename)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data.get("product"):
                    product_payloads.append(data)
        except Exception as e:
            print(f"Error reading {filename}: {e}")

    if not product_payloads:
        return json.dumps({"error": "No product SOP payloads available."})

    available_products = [str(p.get("product")) for p in product_payloads if p.get("product")]
    matched_product = _canonical_product(product, available_products)
    if not matched_product:
        return json.dumps({"error": f"No SOP found for {product} - {issue_type}"})

    data = next((p for p in product_payloads if str(p.get("product", "")).lower() == matched_product.lower()), None)
    if not data:
        return json.dumps({"error": f"No SOP found for {product} - {issue_type}"})

    issue_types = [str(it).strip() for it in (data.get("issue_types", []) or []) if str(it).strip()]
    issue_type_matched = False
    if issue_type:
        issue_type_matched = issue_type.strip().lower() in [it.lower() for it in issue_types]

    # Return product SOP even when issue_type is unknown so planner still has usable guidance.
    return json.dumps({
        "product": data.get("product"),
        "use_case_id": data.get("use_case_id"),
        "kb_id": data.get("kb_id"),
        "supported_flow_groups": data.get("supported_flow_groups", []),
        "issue_types": issue_types,
        "trigger_phrases": data.get("trigger_phrases", []),
        "required_questions": data.get("required_questions"),
        "optional_questions": data.get("optional_questions", []),
        "decision_tree": data.get("decision_tree"),
        "resolution_steps": data.get("resolution_steps"),
        "root_cause_patterns": data.get("root_cause_patterns", []),
        "action_candidates": data.get("action_candidates", []),
        "escalation_conditions": data.get("escalation_conditions", []),
        "verification_expectations": data.get("verification_expectations", {}),
        "integration_notes": data.get("integration_notes", data.get("local_vs_cloud_execution_notes", "")),
        "simulated_actions": data.get("simulated_actions", []),
        "requested_product": product,
        "requested_issue_type": issue_type,
        "issue_type_matched": issue_type_matched,
    })

get_supported_use_cases = FunctionTool(func=_get_supported_use_cases)
sop_retriever = FunctionTool(func=_sop_retriever)
