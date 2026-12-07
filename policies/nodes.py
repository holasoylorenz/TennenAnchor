"""
Abstract Behavior Tree Nodes for Desktop Automation Policies.

Implements the formal Behavior Tree specification for robust OS-level interaction:
- NodeStatus: SUCCESS, FAILURE, RUNNING
- Composite Nodes: Selector (Fallback with dynamic branch re-weighting), Sequence
- Leaf Nodes: ConditionNode (Predicates), ActionNode (Actuation primitives), VerifyNode (Post-condition assertions)
"""

from __future__ import annotations

import ast
from enum import Enum
import logging
import operator
import time
from typing import Any, Callable, Dict, List, Optional, Union

logger = logging.getLogger("tennenanchor.policies")

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_SAFE_UNARYOPS = {
    ast.Not: operator.not_,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_CMPOPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


def _safe_eval_ast(node: ast.AST, env: Dict[str, Any]) -> Any:
    """Strictly evaluates safe boolean/arithmetic/comparison AST nodes without allowing code execution."""
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise KeyError(f"Unknown variable '{node.id}'")
    if isinstance(node, ast.List):
        return [_safe_eval_ast(e, env) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_safe_eval_ast(e, env) for e in node.elts)
    if isinstance(node, ast.Set):
        return {_safe_eval_ast(e, env) for e in node.elts}
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
        return _SAFE_UNARYOPS[type(node.op)](_safe_eval_ast(node.operand, env))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
        return _SAFE_BINOPS[type(node.op)](_safe_eval_ast(node.left, env), _safe_eval_ast(node.right, env))
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for val in node.values:
                result = _safe_eval_ast(val, env)
                if not result:
                    return result
            return result
        if isinstance(node.op, ast.Or):
            result = False
            for val in node.values:
                result = _safe_eval_ast(val, env)
                if result:
                    return result
            return result
    if isinstance(node, ast.Compare):
        left = _safe_eval_ast(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            if type(op) not in _SAFE_CMPOPS:
                raise ValueError(f"Unsupported comparison operator: {type(op).__name__}")
            right = _safe_eval_ast(comparator, env)
            if not _SAFE_CMPOPS[type(op)](left, right):
                return False
            left = right
        return True
    raise ValueError(f"Disallowed expression node: {type(node).__name__}")


def safe_eval_expression(expr: str, env: Dict[str, Any]) -> bool:
    """Safely evaluates a declarative condition expression against context variables."""
    tree = ast.parse(expr, mode="eval")
    return bool(_safe_eval_ast(tree, env))


_CONTROL_TYPE_ALIASES: Dict[str, tuple] = {
    "button": ("button", "buttoncontrol", "btn"),
    "btn": ("button", "buttoncontrol", "btn"),
    "edit": ("edit", "editcontrol", "documentcontrol"),
    "document": ("document", "documentcontrol", "edit"),
    "menuitem": ("menuitem", "menuitemcontrol", "menu"),
    "menu": ("menuitem", "menuitemcontrol", "menu"),
    "checkbox": ("checkbox", "checkboxcontrol", "check"),
    "check": ("checkbox", "checkboxcontrol", "check"),
    "radiobutton": ("radiobutton", "radiobuttoncontrol", "radio"),
    "radio": ("radiobutton", "radiobuttoncontrol", "radio"),
    "combobox": ("combobox", "comboboxcontrol", "combo"),
    "combo": ("combobox", "comboboxcontrol", "combo"),
    "tabitem": ("tabitem", "tabitemcontrol", "tab"),
    "tab": ("tabitem", "tabitemcontrol", "tab"),
    "hyperlink": ("hyperlink", "hyperlinkcontrol", "link"),
    "link": ("hyperlink", "hyperlinkcontrol", "link"),
    "listitem": ("listitem", "listitemcontrol", "item"),
    "item": ("listitem", "listitemcontrol", "item"),
    "treeitem": ("treeitem", "treeitemcontrol", "tree"),
    "tree": ("treeitem", "treeitemcontrol", "tree"),
}


def _find_uia_controls_by_type(root_ctrl: Any, control_type: str, max_depth: int = 8) -> List[Any]:
    """Walks UIA descendants to find controls matching `control_type` (e.g. 'TabItem' or 'TabItemControl')."""
    import uiautomation as auto

    target_norm = control_type.strip().lower()
    target_with_suffix = target_norm if target_norm.endswith("control") else f"{target_norm}control"
    matches: List[Any] = []
    for ctrl, _ in auto.WalkControl(root_ctrl, includeTop=False, maxDepth=max_depth):
        try:
            c_name = (ctrl.ControlTypeName or "").lower()
            if c_name in (target_norm, target_with_suffix):
                matches.append(ctrl)
        except Exception:
            continue
    return matches


class NodeStatus(str, Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    RUNNING = "RUNNING"


class ExecutionContext:
    """Carries execution state, parameters, hardware controllers, and perception parsers."""

    def __init__(
        self,
        params: Optional[Dict[str, Any]] = None,
        hwnd: Optional[int] = None,
        controller: Optional[Any] = None,
        parser: Optional[Any] = None,
    ) -> None:
        self.params: Dict[str, Any] = params or {}
        self.hwnd: Optional[int] = hwnd
        self.variables: Dict[str, Any] = {}
        self.telemetry: List[Dict[str, Any]] = []

        # Lazy loading of controller and parser if not provided
        if controller is None:
            from actuation.controller import DesktopController
            self.controller = DesktopController()
        else:
            self.controller = controller

        if parser is None:
            from perception.edge_parser import EdgeUIAParser
            self.parser = EdgeUIAParser()
        else:
            self.parser = parser

    def interpolate(self, text: str) -> str:
        """Interpolates {param} tokens from context parameters and variables."""
        result = text
        merged = {**self.params, **self.variables}
        for k, v in merged.items():
            result = result.replace(f"{{{k}}}", str(v))
        return result


class BehaviorNode:
    """Base class for all Behavior Tree nodes."""

    def __init__(
        self,
        node_id: str,
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        self.node_id = node_id
        self.name = name or node_id
        self.description = description
        self.weight = float(weight)
        self.success_count = success_count
        self.failure_count = failure_count

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        raise NotImplementedError

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.node_id,
            "name": self.name,
            "description": self.description,
            "weight": self.weight,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BehaviorNode:
        node_type = data.get("type", "").lower()
        if node_type == "selector":
            return SelectorNode.from_dict(data)
        elif node_type == "sequence":
            return SequenceNode.from_dict(data)
        elif node_type == "condition":
            return ConditionNode.from_dict(data)
        elif node_type == "action":
            return ActionNode.from_dict(data)
        elif node_type == "verify":
            return VerifyNode.from_dict(data)
        elif node_type in ("jev_decision", "jev_selector"):
            return JevDecisionNode.from_dict(data)
        else:
            raise ValueError(f"Unknown behavior node type: {node_type}")



class SelectorNode(BehaviorNode):
    """
    Selector / Fallback Composite Node ('?').
    Tries child branches in descending order of learned weight (confidence).
    Succeeds immediately if any child succeeds.
    Dynamically adjusts branch weights when a fallback resolves an obstacle.
    """

    def __init__(
        self,
        node_id: str,
        children: Optional[List[BehaviorNode]] = None,
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        super().__init__(node_id, name, description, weight, success_count, failure_count)
        self.children: List[BehaviorNode] = children or []

    def add_child(self, child: BehaviorNode) -> SelectorNode:
        self.children.append(child)
        return self

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        # Sort children by weight descending (probabilistic routing / learned priority)
        sorted_children = sorted(self.children, key=lambda c: c.weight, reverse=True)

        for idx, child in enumerate(sorted_children):
            t0 = time.perf_counter()
            status = child.tick(ctx)
            dt_ms = (time.perf_counter() - t0) * 1000

            if status == NodeStatus.SUCCESS:
                child.success_count += 1
                # Reward successful branch
                child.weight = min(10.0, child.weight + 0.1)
                self.success_count += 1
                ctx.telemetry.append({
                    "node_id": self.node_id,
                    "event": "selector_success",
                    "chosen_branch": child.node_id,
                    "branch_rank": idx + 1,
                    "latency_ms": dt_ms,
                })
                return NodeStatus.SUCCESS
            else:
                child.failure_count += 1
                # Penalize failing branch slightly
                child.weight = max(0.1, child.weight - 0.1)
                ctx.telemetry.append({
                    "node_id": self.node_id,
                    "event": "selector_branch_failed",
                    "failed_branch": child.node_id,
                    "branch_rank": idx + 1,
                    "latency_ms": dt_ms,
                })

        self.failure_count += 1
        return NodeStatus.FAILURE

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["type"] = "selector"
        d["children"] = [c.to_dict() for c in self.children]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SelectorNode:
        children = [BehaviorNode.from_dict(c) for c in data.get("children", [])]
        return cls(
            node_id=data.get("id", "selector"),
            children=children,
            name=data.get("name", ""),
            description=data.get("description", ""),
            weight=data.get("weight", 1.0),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
        )


class JevDecisionNode(BehaviorNode):
    """
    TypeSafe Jev (RLCD) Probabilistic Decision Composite Node.
    Evaluates active UI state / branch alternatives via Jev's fast Decisions API (sub-100ms).
    Chooses the optimal child branch by calibrated RLCD probability and executes it.
    Falls back gracefully to static learned weights if Jev is offline or unconfigured.
    """

    def __init__(
        self,
        node_id: str,
        children: Optional[List[BehaviorNode]] = None,
        instructions: str = "Select the optimal action branch based on active UI state",
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        super().__init__(node_id, name, description, weight, success_count, failure_count)
        self.children: List[BehaviorNode] = children or []
        self.instructions = instructions

    def add_child(self, child: BehaviorNode) -> JevDecisionNode:
        self.children.append(child)
        return self

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        if not self.children:
            return NodeStatus.FAILURE

        # Gather criteria from child nodes
        criteria = {
            c.node_id: c.description or c.name or f"Execute branch {c.node_id}"
            for c in self.children
        }

        # Query UIA foreground state
        inspect_res = ctx.parser.parse_active_window()
        window_title = inspect_res.get("window", "")
        controls = [el.get("name", "") for el in inspect_res.get("elements", []) if el.get("name")][:15]

        # Attempt fast Jev decision via OpenRouterClient
        chosen_id: Optional[str] = None
        jev_latency_ms: float = 0.0

        try:
            from agent.openrouter_client import OpenRouterClient
            client = OpenRouterClient()
            if client.is_configured():
                t0 = time.perf_counter()
                state_payload = {
                    "window": window_title,
                    "controls": controls,
                    "params": ctx.params,
                }
                questions = {
                    "decision": {
                        "type": "choice",
                        "instructions": self.instructions,
                        "criteria": criteria,
                    }
                }
                res = client.call_jev(state_payload, questions)
                jev_latency_ms = (time.perf_counter() - t0) * 1000
                ans = res.get("answers", {}).get("decision", {})
                chosen_id = ans.get("choice")
        except Exception as e:
            logger.debug("Jev decision fallback: %s", e)

        # Fallback: if Jev didn't pick or is offline, sort by child weight
        if not chosen_id or chosen_id not in criteria:
            sorted_children = sorted(self.children, key=lambda c: c.weight, reverse=True)
        else:
            sorted_children = sorted(
                self.children,
                key=lambda c: (100.0 if c.node_id == chosen_id else c.weight),
                reverse=True,
            )

        # Execute branches
        for idx, child in enumerate(sorted_children):
            t0 = time.perf_counter()
            status = child.tick(ctx)
            dt_ms = (time.perf_counter() - t0) * 1000

            if status == NodeStatus.SUCCESS:
                child.success_count += 1
                child.weight = min(10.0, child.weight + 0.1)
                self.success_count += 1
                ctx.telemetry.append({
                    "node_id": self.node_id,
                    "event": "jev_decision_success",
                    "chosen_branch": child.node_id,
                    "jev_preferred": (child.node_id == chosen_id),
                    "jev_latency_ms": round(jev_latency_ms, 1),
                    "latency_ms": dt_ms,
                })
                return NodeStatus.SUCCESS
            else:
                child.failure_count += 1
                child.weight = max(0.1, child.weight - 0.1)
                ctx.telemetry.append({
                    "node_id": self.node_id,
                    "event": "jev_decision_branch_failed",
                    "failed_branch": child.node_id,
                    "branch_rank": idx + 1,
                    "latency_ms": dt_ms,
                })

        self.failure_count += 1
        return NodeStatus.FAILURE

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["type"] = "jev_decision"
        d["instructions"] = self.instructions
        d["children"] = [c.to_dict() for c in self.children]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> JevDecisionNode:
        children = [BehaviorNode.from_dict(c) for c in data.get("children", [])]
        return cls(
            node_id=data.get("id", "jev_decision"),
            children=children,
            instructions=data.get("instructions", "Select the optimal action branch based on active UI state"),
            name=data.get("name", ""),
            description=data.get("description", ""),
            weight=data.get("weight", 1.0),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
        )


class SequenceNode(BehaviorNode):
    """
    Sequence Composite Node ('->').
    Executes children in strict sequential order.
    Fails immediately if any child fails.
    """

    def __init__(
        self,
        node_id: str,
        children: Optional[List[BehaviorNode]] = None,
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        super().__init__(node_id, name, description, weight, success_count, failure_count)
        self.children: List[BehaviorNode] = children or []

    def add_child(self, child: BehaviorNode) -> SequenceNode:
        self.children.append(child)
        return self

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        for child in self.children:
            t0 = time.perf_counter()
            status = child.tick(ctx)
            dt_ms = (time.perf_counter() - t0) * 1000

            if status != NodeStatus.SUCCESS:
                self.failure_count += 1
                ctx.telemetry.append({
                    "node_id": self.node_id,
                    "event": "sequence_halted",
                    "failing_step": child.node_id,
                    "latency_ms": dt_ms,
                })
                return NodeStatus.FAILURE

        self.success_count += 1
        return NodeStatus.SUCCESS

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["type"] = "sequence"
        d["children"] = [c.to_dict() for c in self.children]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SequenceNode:
        children = [BehaviorNode.from_dict(c) for c in data.get("children", [])]
        return cls(
            node_id=data.get("id", "sequence"),
            children=children,
            name=data.get("name", ""),
            description=data.get("description", ""),
            weight=data.get("weight", 1.0),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
        )


class ConditionNode(BehaviorNode):
    """
    Condition Leaf Node ('[C]').
    Evaluates a boolean state predicate without side-effects.
    """

    def __init__(
        self,
        node_id: str,
        predicate: Dict[str, Any],
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        super().__init__(node_id, name, description, weight, success_count, failure_count)
        self.predicate = predicate

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        pred_type = self.predicate.get("type", "in_range")

        # Range check on a parameter
        if pred_type == "in_range":
            var_name = self.predicate.get("var", "index")
            val = ctx.params.get(var_name)
            if val is None:
                return NodeStatus.FAILURE
            try:
                num_val = float(val)
                min_v = float(self.predicate.get("min", float("-inf")))
                max_v = float(self.predicate.get("max", float("inf")))
                if min_v <= num_val <= max_v:
                    return NodeStatus.SUCCESS
                return NodeStatus.FAILURE
            except ValueError:
                return NodeStatus.FAILURE

        # Equality check
        elif pred_type == "equals":
            var_name = self.predicate.get("var", "")
            expected = self.predicate.get("value")
            actual = ctx.params.get(var_name, ctx.variables.get(var_name))
            if str(actual) == str(expected):
                return NodeStatus.SUCCESS
            return NodeStatus.FAILURE

        # UIA element existence check
        elif pred_type == "has_control":
            c_type = self.predicate.get("control_type")
            target_idx = self.predicate.get("index")
            active = ctx.parser.parse_active_window()
            elements = active.get("elements", [])
            if c_type:
                c_norm = str(c_type).strip().lower()
                c_base = c_norm[:-7] if c_norm.endswith("control") else c_norm
                allowed_types = set(_CONTROL_TYPE_ALIASES.get(c_base, (c_norm, c_base))) | {c_norm}
                matches = [
                    el for el in elements
                    if (el.get("type") or "").strip().lower() in allowed_types
                ]
            else:
                matches = list(elements)
            if target_idx is not None:
                try:
                    idx_str = ctx.interpolate(str(target_idx))
                    idx = int(idx_str)
                except (TypeError, ValueError):
                    return NodeStatus.FAILURE
                one_based = bool(self.predicate.get("one_based", False))
                pos = idx - 1 if one_based else idx
                if 0 <= pos < len(matches):
                    return NodeStatus.SUCCESS
                return NodeStatus.FAILURE
            if len(matches) > 0:
                return NodeStatus.SUCCESS
            return NodeStatus.FAILURE

        # Custom boolean expression (safe AST evaluation — never calls raw eval())
        elif pred_type == "expression":
            expr = self.predicate.get("expr", "True")
            try:
                eval_env = {**ctx.params, **ctx.variables}
                if safe_eval_expression(expr, eval_env):
                    return NodeStatus.SUCCESS
                return NodeStatus.FAILURE
            except Exception as e:
                logger.debug("Condition eval error '%s': %s", expr, e)
                return NodeStatus.FAILURE

        return NodeStatus.FAILURE

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["type"] = "condition"
        d["predicate"] = self.predicate
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ConditionNode:
        return cls(
            node_id=data.get("id", "condition"),
            predicate=data.get("predicate", {}),
            name=data.get("name", ""),
            description=data.get("description", ""),
            weight=data.get("weight", 1.0),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
        )


class ActionNode(BehaviorNode):
    """
    Action Leaf Node ('(A)').
    Executes an actuation primitive via DesktopController or UIA.
    """

    def __init__(
        self,
        node_id: str,
        action: Dict[str, Any],
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        super().__init__(node_id, name, description, weight, success_count, failure_count)
        self.action = action

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        act_type = self.action.get("type", "").lower()
        wait_ms = float(self.action.get("wait_ms", 150))

        try:
            res: Any = None
            # Hotkey dispatch
            if act_type == "hotkey":
                raw_keys = self.action.get("keys", [])
                keys = [ctx.interpolate(k) for k in raw_keys]
                repeat = int(self.action.get("repeat", 1))
                for _ in range(max(1, repeat)):
                    res = ctx.controller.hotkey(keys, target_hwnd=ctx.hwnd)
                    if isinstance(res, dict) and res.get("status") != "ok":
                        logger.warning("ActionNode '%s' hotkey failed: %s", self.node_id, res.get("error"))
                        return NodeStatus.FAILURE
                    if repeat > 1:
                        time.sleep(0.08)

            # Type text
            elif act_type == "type":
                text = ctx.interpolate(self.action.get("text", ""))
                res = ctx.controller.type_text(text, target_hwnd=ctx.hwnd)

            # Single keypress
            elif act_type == "press_key":
                key = ctx.interpolate(self.action.get("key", ""))
                res = ctx.controller.press_key(key, target_hwnd=ctx.hwnd)

            # Direct coordinate click
            elif act_type == "click":
                x = int(ctx.interpolate(str(self.action.get("x", 0))))
                y = int(ctx.interpolate(str(self.action.get("y", 0))))
                res = ctx.controller.click(x, y, target_hwnd=ctx.hwnd)

            # UIA Accessibility Selection Item Pattern
            elif act_type == "uia_select":
                c_type = self.action.get("control_type", "TabItem")
                idx_raw = ctx.interpolate(str(self.action.get("index", "0")))
                idx = int(idx_raw)

                import uiautomation as auto
                hwnd = ctx.hwnd or ctx.controller.get_foreground_hwnd()
                ctrl = auto.ControlFromHandle(hwnd)
                items = _find_uia_controls_by_type(ctrl, c_type)
                # Support 1-based tab indexing when policies pass 1..N (fallback to 0-based if idx==0)
                pos = idx - 1 if (idx > 0 and idx <= len(items) and self.action.get("one_based", False)) else idx
                if 0 <= pos < len(items):
                    pattern = items[pos].GetSelectionItemPattern()
                    if pattern:
                        pattern.Select()
                    else:
                        rect = items[pos].BoundingRectangle
                        res = ctx.controller.click(rect.xcenter(), rect.ycenter(), target_hwnd=ctx.hwnd)
                else:
                    return NodeStatus.FAILURE

            # Pause / Settle
            elif act_type == "wait":
                time.sleep(wait_ms / 1000.0)
                return NodeStatus.SUCCESS

            else:
                logger.warning("Unrecognized action type: %s", act_type)
                return NodeStatus.FAILURE

            if isinstance(res, dict) and res.get("status") != "ok":
                logger.warning("ActionNode '%s' failed: %s", self.node_id, res.get("error"))
                return NodeStatus.FAILURE

            if wait_ms > 0:
                time.sleep(wait_ms / 1000.0)

            return NodeStatus.SUCCESS

        except Exception as e:
            logger.warning("ActionNode '%s' failed: %s", self.node_id, e)
            return NodeStatus.FAILURE

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["type"] = "action"
        d["action"] = self.action
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ActionNode:
        return cls(
            node_id=data.get("id", "action"),
            action=data.get("action", {}),
            name=data.get("name", ""),
            description=data.get("description", ""),
            weight=data.get("weight", 1.0),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
        )


class VerifyNode(BehaviorNode):
    """
    Verify Leaf Node ('[V]').
    Asserts that the target post-condition was achieved within a configured timeout.
    """

    def __init__(
        self,
        node_id: str,
        verify: Dict[str, Any],
        timeout_ms: float = 800.0,
        name: str = "",
        description: str = "",
        weight: float = 1.0,
        success_count: int = 0,
        failure_count: int = 0,
    ) -> None:
        super().__init__(node_id, name, description, weight, success_count, failure_count)
        self.verify = verify
        self.timeout_ms = timeout_ms

    def tick(self, ctx: ExecutionContext) -> NodeStatus:
        v_type = self.verify.get("type", "window_title")
        expected = ctx.interpolate(str(self.verify.get("value", "")))
        deadline = time.perf_counter() + (self.timeout_ms / 1000.0)

        while time.perf_counter() < deadline:
            active = ctx.parser.parse_active_window()
            win_title = active.get("window", "")

            # Title contains check
            if v_type == "window_title":
                if expected.lower() in win_title.lower():
                    return NodeStatus.SUCCESS

            # Control selection check
            elif v_type == "control_selected":
                c_type = self.verify.get("control_type", "TabItem")
                idx = int(ctx.interpolate(str(self.verify.get("index", 0))))
                import uiautomation as auto
                hwnd = ctx.hwnd or ctx.controller.get_foreground_hwnd()
                ctrl = auto.ControlFromHandle(hwnd)
                items = _find_uia_controls_by_type(ctrl, c_type)
                if 0 <= idx < len(items):
                    sel = items[idx].GetSelectionItemPattern()
                    if sel and sel.IsSelected:
                        return NodeStatus.SUCCESS

            # Generic non-empty elements
            elif v_type == "has_elements":
                if len(active.get("elements", [])) >= int(expected or 1):
                    return NodeStatus.SUCCESS

            time.sleep(0.08)

        return NodeStatus.FAILURE

    def to_dict(self) -> Dict[str, Any]:
        d = super().to_dict()
        d["type"] = "verify"
        d["verify"] = self.verify
        d["timeout_ms"] = self.timeout_ms
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> VerifyNode:
        return cls(
            node_id=data.get("id", "verify"),
            verify=data.get("verify", {}),
            timeout_ms=data.get("timeout_ms", 800.0),
            name=data.get("name", ""),
            description=data.get("description", ""),
            weight=data.get("weight", 1.0),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
        )
