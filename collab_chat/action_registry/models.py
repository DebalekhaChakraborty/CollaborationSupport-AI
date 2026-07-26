from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field

class ActionDefinition(BaseModel):
    action_id: str
    product: str
    integration: Optional[str] = None
    flow_group: Optional[str] = None
    issue_types: List[str]
    description: str
    required_inputs: List[str] = Field(default_factory=list)
    optional_inputs: List[str] = Field(default_factory=list)
    preconditions: List[str] = Field(default_factory=list)
    execution_type: str = "simulated"
    risk_level: str = "low"
    requires_approval: bool = False
    verification_rules: List[str] = Field(default_factory=list)
    success_criteria: str
    failure_modes: List[str] = Field(default_factory=list)
    user_visible_label: str
    integration_target: Optional[str] = None
    future_automation_requirements: Optional[str] = None
    notes_for_future_real_integration: Optional[str] = None
