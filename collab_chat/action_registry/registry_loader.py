import os
import json
import glob
from typing import List, Dict, Any, Optional
from collab_chat.action_registry.models import ActionDefinition

REGISTRY_DIR = os.path.join(os.path.dirname(__file__), "actions")

class RegistryLoader:
    """Loads and provides access to JSON-based action definitions."""
    
    def __init__(self):
        self._actions: Dict[str, ActionDefinition] = {}
        self._load_registry()

    def _load_registry(self) -> None:
        """Load all valid JSON action files into the registry."""
        for path in sorted(glob.glob(os.path.join(REGISTRY_DIR, "*.json"))):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    # Convert 'id' -> 'action_id' mapped in our model if needed
                    if "id" in data and "action_id" not in data:
                        data["action_id"] = data["id"]
                    action = ActionDefinition(**data)
                    self._actions[action.action_id] = action
            except Exception as e:
                print(f"[action_registry] Failed to load {path}: {e}")

    def get_action(self, action_id: str) -> Optional[ActionDefinition]:
        return self._actions.get(action_id)

    def get_all_actions(self) -> List[ActionDefinition]:
        return list(self._actions.values())

    def get_actions_by_product(self, product: str) -> List[ActionDefinition]:
        return [a for a in self._actions.values() if a.product.lower() == product.lower()]

registry = RegistryLoader()
