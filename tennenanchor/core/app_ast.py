"""
Application State Tree (App-AST) Engine for Windows Desktop Automation.
Models applications as queryable, typed state-action graphs with lightweight predicate matching,
pre-compiled action recipes, and self-refining profile storage.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple


from tennenanchor.paths import get_bundled_profiles_dir

logger = logging.getLogger("desktop_harness.app_ast")

DEFAULT_PROFILES_DIR = get_bundled_profiles_dir()


@dataclass
class AppPredicate:
    """Predicate evaluating whether an observed UI matches a specific AppState."""
    title_contains: Optional[str] = None
    title_regex: Optional[str] = None
    has_controls: List[str] = field(default_factory=list)
    min_controls: int = 0
    max_controls: Optional[int] = None

    def evaluate(self, window_name: str, elements: List[Dict[str, Any]]) -> bool:
        if self.title_contains and self.title_contains.lower() not in window_name.lower():
            return False

        if self.title_regex:
            try:
                if not re.search(self.title_regex, window_name, re.IGNORECASE):
                    return False
            except re.error:
                return False

        if len(elements) < self.min_controls:
            return False

        if self.max_controls is not None and len(elements) > self.max_controls:
            return False

        if self.has_controls:
            # Control names in lower case
            element_names = {
                (el.get("name") or "").strip().lower()
                for el in elements
            }
            element_types = {
                (el.get("type") or "").strip().lower()
                for el in elements
            }
            for required in self.has_controls:
                req_lower = required.strip().lower()
                matched = any(req_lower in name for name in element_names) or (req_lower in element_types)
                if not matched:
                    return False

        return True

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None and (not isinstance(v, list) or len(v) > 0)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AppPredicate:
        return cls(
            title_contains=data.get("title_contains"),
            title_regex=data.get("title_regex"),
            has_controls=data.get("has_controls", []),
            min_controls=data.get("min_controls", 0),
            max_controls=data.get("max_controls"),
        )


@dataclass
class AppState:
    """An identifiable state node in the application's UI hierarchy."""
    state_id: str
    name: str
    description: str
    predicate: AppPredicate
    available_recipes: List[str] = field(default_factory=list)
    confidence: float = 1.0
    observation_signature: Optional[Dict[str, Any]] = None
    is_modal: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "state_id": self.state_id,
            "name": self.name,
            "description": self.description,
            "predicate": self.predicate.to_dict(),
            "available_recipes": self.available_recipes,
            "confidence": self.confidence,
        }
        if self.is_modal:
            d["is_modal"] = True
        if self.observation_signature:
            d["observation_signature"] = self.observation_signature
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AppState:
        return cls(
            state_id=data["state_id"],
            name=data.get("name", data["state_id"]),
            description=data.get("description", ""),
            predicate=AppPredicate.from_dict(data.get("predicate", {})),
            available_recipes=data.get("available_recipes", []),
            confidence=float(data.get("confidence", 1.0)),
            observation_signature=data.get("observation_signature"),
            is_modal=bool(data.get("is_modal", False)),
        )


@dataclass
class RecipeStep:
    """A single atomic action within a multi-step macro recipe."""
    action: str  # hotkey, click_control, type_text, press_key, wait_state, sleep
    target: Optional[str] = None  # Control label or selector
    keys: Optional[List[str]] = None
    text: Optional[str] = None
    press_enter: bool = False
    wait_ms: int = 250
    expected_state: Optional[str] = None
    recovery_policy: Optional[str] = "retry"  # retry, fallback_hotkey, dismiss_dialog, abort

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None and (v is not False or k == "press_enter")}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> RecipeStep:
        return cls(
            action=data.get("action", "click_control"),
            target=data.get("target"),
            keys=data.get("keys"),
            text=data.get("text"),
            press_enter=data.get("press_enter", False),
            wait_ms=data.get("wait_ms", 250),
            expected_state=data.get("expected_state"),
            recovery_policy=data.get("recovery_policy", "retry"),
        )


@dataclass
class RecipeParameter:
    """Declared parameter for an AppRecipe macro."""
    name: str
    type: str = "string"
    required: bool = True
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = {"name": self.name, "type": self.type, "required": self.required}
        if self.description:
            d["description"] = self.description
        return d

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"RecipeParameter('{self.name}', type='{self.type}')"

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, str):
            return self.name == other
        if isinstance(other, RecipeParameter):
            return self.name == other.name and self.type == other.type and self.required == other.required
        return False

    def __hash__(self) -> int:
        return hash(self.name)

    @classmethod
    def from_any(cls, item: Any) -> RecipeParameter:
        if isinstance(item, str):
            return cls(name=item)
        elif isinstance(item, dict):
            return cls(
                name=item.get("name", ""),
                type=item.get("type", "string"),
                required=item.get("required", True),
                description=item.get("description", ""),
            )
        elif isinstance(item, RecipeParameter):
            return item
        return cls(name=str(item))


@dataclass
class AppRecipe:
    """Parameterized composite macro recipe transitioning an application between states."""
    recipe_id: str
    name: str
    description: str
    parameters: List[RecipeParameter] = field(default_factory=list)
    initial_state: Optional[str] = None
    expected_final_state: Optional[str] = None
    steps: List[RecipeStep] = field(default_factory=list)
    precondition: Optional[str] = None
    postcondition: Optional[str] = None
    failure_policy: str = "recover_via_ledger"  # abort, retry, recover_via_ledger
    artifact_postconditions: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        if self.parameters:
            self.parameters = [RecipeParameter.from_any(p) for p in self.parameters]

    @property
    def parameter_names(self) -> List[str]:
        return [p.name for p in self.parameters]

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "recipe_id": self.recipe_id,
            "name": self.name,
            "description": self.description,
            "parameters": [p.to_dict() for p in self.parameters],
            "initial_state": self.initial_state,
            "expected_final_state": self.expected_final_state,
            "precondition": self.precondition,
            "postcondition": self.postcondition,
            "failure_policy": self.failure_policy,
            "steps": [s.to_dict() for s in self.steps],
        }
        if self.artifact_postconditions:
            d["artifact_postconditions"] = self.artifact_postconditions
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AppRecipe:
        raw_params = data.get("parameters", [])
        return cls(
            recipe_id=data["recipe_id"],
            name=data.get("name", data["recipe_id"]),
            description=data.get("description", ""),
            parameters=[RecipeParameter.from_any(p) for p in raw_params],
            initial_state=data.get("initial_state"),
            expected_final_state=data.get("expected_final_state"),
            precondition=data.get("precondition"),
            postcondition=data.get("postcondition"),
            failure_policy=data.get("failure_policy", "recover_via_ledger"),
            artifact_postconditions=data.get("artifact_postconditions"),
            steps=[RecipeStep.from_dict(s) for s in data.get("steps", [])],
        )


@dataclass
class AppProfile:
    """Full App-AST definition for an application."""
    app_id: str
    name: str
    executable_patterns: List[str] = field(default_factory=list)
    window_classes: List[str] = field(default_factory=list)
    states: Dict[str, AppState] = field(default_factory=dict)
    recipes: Dict[str, AppRecipe] = field(default_factory=dict)
    domain_hints: Dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def _state_specificity(state: AppState) -> Tuple[int, int, int, int]:
        """Higher score = more specific state predicate (modals & control-rich predicates checked first)."""
        pred = state.predicate
        return (
            1 if state.is_modal else 0,
            len(pred.has_controls),
            (1 if pred.title_regex else 0) + (1 if pred.title_contains else 0),
            pred.min_controls,
        )

    def classify_state(self, window_name: str, elements: List[Dict[str, Any]]) -> Optional[str]:
        """Evaluates predicates in specificity order (modal & strict states first) to identify current AppState ID."""
        ordered_states = sorted(
            self.states.items(),
            key=lambda item: self._state_specificity(item[1]),
            reverse=True,
        )
        for state_id, state in ordered_states:
            if state.predicate.evaluate(window_name, elements):
                return state_id
        return None

    def find_transition_path(self, from_state: str, to_state: str) -> Optional[List[str]]:
        """
        Computes the shortest macro recipe sequence to transition the application
        from `from_state` to `to_state` using Breadth-First Search over the App-AST state graph.
        Returns a list of recipe_ids, or None if no transition path exists.
        """
        if from_state == to_state:
            return []

        if from_state not in self.states or to_state not in self.states:
            return None

        # Build adjacency list: node -> list of (neighbor, recipe_id)
        adj: Dict[str, List[Tuple[str, str]]] = {s: [] for s in self.states}

        for recipe_id, recipe in self.recipes.items():
            init_s = recipe.initial_state
            final_s = recipe.expected_final_state
            if init_s and final_s and init_s in self.states and final_s in self.states:
                adj[init_s].append((final_s, recipe_id))
            elif not init_s and final_s and final_s in self.states:
                # Can be invoked from any state that lists this recipe
                for s_id, s_obj in self.states.items():
                    if recipe_id in s_obj.available_recipes:
                        adj[s_id].append((final_s, recipe_id))

        # BFS queue: (current_state, path_of_recipe_ids)
        queue: Deque[Tuple[str, List[str]]] = deque([(from_state, [])])
        visited: Set[str] = {from_state}

        while queue:
            curr_state, path = queue.popleft()
            if curr_state == to_state:
                return path

            for neighbor, recipe_id in adj.get(curr_state, []):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, path + [recipe_id]))

        return None

    def verify_graph_integrity(self) -> Dict[str, Any]:
        """
        Validates the mathematical graph structure of the App-AST profile.
        Detects missing state references, dead ends, orphan states, and recipe parameter integrity.
        """
        missing_states: List[str] = []
        missing_recipes: List[str] = []
        orphan_states: List[str] = []
        dead_ends: List[str] = []
        undeclared_parameters: List[str] = []

        in_degree: Dict[str, int] = {s: 0 for s in self.states}
        out_degree: Dict[str, int] = {s: 0 for s in self.states}

        # Check recipe state references & step parameter template variables
        for r_id, r in self.recipes.items():
            if r.initial_state and r.initial_state not in self.states:
                missing_states.append(f"Recipe '{r_id}' initial_state '{r.initial_state}' not in states")
            if r.expected_final_state and r.expected_final_state not in self.states:
                missing_states.append(f"Recipe '{r_id}' expected_final_state '{r.expected_final_state}' not in states")

            if r.initial_state in self.states and r.expected_final_state in self.states:
                out_degree[r.initial_state] += 1
                in_degree[r.expected_final_state] += 1
            elif not r.initial_state and r.expected_final_state in self.states:
                for s_id, s_obj in self.states.items():
                    if r_id in s_obj.available_recipes:
                        out_degree[s_id] += 1
                        in_degree[r.expected_final_state] += 1

            # Lint step parameter variables against declared parameters
            declared = set(r.parameter_names)
            for s_idx, step in enumerate(r.steps):
                check_strs = [step.text or "", step.target or "", step.expected_state or ""]
                if step.keys:
                    check_strs.extend(step.keys)
                for s in check_strs:
                    for var in re.findall(r"\{([a-zA-Z0-9_]+)\}", s):
                        if var not in declared:
                            undeclared_parameters.append(
                                f"Recipe '{r_id}' step {s_idx + 1} uses undeclared parameter '{{{var}}}'"
                            )

        # Check state recipe references
        for s_id, s in self.states.items():
            for r_id in s.available_recipes:
                if r_id not in self.recipes:
                    missing_recipes.append(f"State '{s_id}' references missing recipe '{r_id}'")

            # Modal barrier states are prompt dialogs handled by interruption handler
            if not s.is_modal:
                if in_degree[s_id] == 0 and out_degree[s_id] == 0:
                    orphan_states.append(s_id)
                elif out_degree[s_id] == 0 and len(s.available_recipes) == 0:
                    dead_ends.append(s_id)

        valid = (
            len(missing_states) == 0
            and len(missing_recipes) == 0
            and len(undeclared_parameters) == 0
        )

        return {
            "valid": valid,
            "app_id": self.app_id,
            "states_count": len(self.states),
            "recipes_count": len(self.recipes),
            "missing_states": missing_states,
            "missing_recipes": missing_recipes,
            "orphan_states": orphan_states,
            "dead_ends": dead_ends,
            "undeclared_parameters": undeclared_parameters,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "app_id": self.app_id,
            "name": self.name,
            "executable_patterns": self.executable_patterns,
            "window_classes": self.window_classes,
            "states": {k: s.to_dict() for k, s in self.states.items()},
            "recipes": {k: r.to_dict() for k, r in self.recipes.items()},
            "domain_hints": self.domain_hints,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AppProfile:
        states = {k: AppState.from_dict(v) for k, v in data.get("states", {}).items()}
        recipes = {k: AppRecipe.from_dict(v) for k, v in data.get("recipes", {}).items()}
        return cls(
            app_id=data["app_id"],
            name=data.get("name", data["app_id"]),
            executable_patterns=data.get("executable_patterns", []),
            window_classes=data.get("window_classes", []),
            states=states,
            recipes=recipes,
            domain_hints=data.get("domain_hints", {}),
        )


class ProfileRegistry:
    """Loads, saves, and discovers AppProfile graphs from storage."""

    def __init__(self, profiles_dir: Optional[Path] = None) -> None:
        self.profiles_dir = profiles_dir or DEFAULT_PROFILES_DIR
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self._cache: Dict[str, AppProfile] = {}
        self.reload()

    def reload(self) -> None:
        self._cache.clear()
        for p in self.profiles_dir.glob("*.json"):
            try:
                content = p.read_text(encoding="utf-8")
                data = json.loads(content)
                profile = AppProfile.from_dict(data)
                self._cache[profile.app_id.lower()] = profile
            except Exception as e:
                logger.warning("Failed to load profile from %s: %s", p.name, e)

    def get(self, app_id: str) -> Optional[AppProfile]:
        return self._cache.get(app_id.lower().strip())

    def list_apps(self) -> List[str]:
        return sorted(list(self._cache.keys()))

    def find_for_window(
        self,
        window_name: str,
        elements: List[Dict[str, Any]],
        process_name: Optional[str] = None,
    ) -> Optional[AppProfile]:
        """Matches an active foreground window to a known AppProfile."""
        # Check process name first
        if process_name:
            proc_clean = process_name.lower()
            for profile in self._cache.values():
                for pat in profile.executable_patterns:
                    if pat.lower() in proc_clean:
                        return profile

        # Check window title
        win_clean = window_name.lower()
        for profile in self._cache.values():
            if profile.name.lower() in win_clean or profile.app_id.lower() in win_clean:
                return profile

        # Check state matches
        for profile in self._cache.values():
            if profile.classify_state(window_name, elements) is not None:
                return profile

        return None

    def save(self, profile: AppProfile) -> Path:
        target_file = self.profiles_dir / f"{profile.app_id.lower()}.json"
        content = json.dumps(profile.to_dict(), indent=2)
        target_file.write_text(content, encoding="utf-8")
        self._cache[profile.app_id.lower()] = profile
        logger.info("Saved AppProfile: %s -> %s", profile.app_id, target_file.name)
        return target_file

    def format_catalog(self) -> str:
        """Formats summary list of all registered App-AST profiles."""
        self.reload()
        apps = self.list_apps()
        lines = [f"Registered App-AST Profiles ({len(apps)}):"]
        for a in apps:
            p = self.get(a)
            if p:
                lines.append(f"• {p.app_id} ({p.name}) - {len(p.states)} states, {len(p.recipes)} verified recipes")
        lines.append("\nQuery specific app via app_query(app='<app_id>') for state tree and recipes.")
        return "\n".join(lines)

    def format_profile(self, app_id: str, tracker_report: Optional[str] = None) -> str:
        """Formats detailed state tree, recipes, and optional friction report for an app."""
        profile = self.get(app_id)
        if not profile:
            return f"Error: Application profile '{app_id}' not found. Available: {', '.join(self.list_apps())}"

        payload = {
            "app_id": profile.app_id,
            "name": profile.name,
            "states": {k: s.name for k, s in profile.states.items()},
            "recipes": {k: f"{r.name} ({len(r.steps)} steps)" for k, r in profile.recipes.items()},
            "domain_hints": profile.domain_hints,
        }
        out = f"[APP-AST PROFILE: {profile.name} ({profile.app_id})]\n{json.dumps(payload, indent=2)}"
        if tracker_report:
            out += f"\n\n{tracker_report}"
        return out

