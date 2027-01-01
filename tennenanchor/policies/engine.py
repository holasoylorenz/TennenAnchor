"""
Policy Execution Engine for TennenAnchor.
Executes declarative Behavior Trees with dynamic fallback weighting,
integrates with the persistent friction ledger, and avoids ad-hoc script generation.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional

from tennenanchor.policies.nodes import (
    BehaviorNode,
    ExecutionContext,
    NodeStatus,
)
from tennenanchor.core.struggle_tracker import StruggleTracker
from tennenanchor.paths import (
    BUNDLED_KNOWLEDGE_DIR,
    get_bundled_policies_dir,
    get_user_data_dir,
)

logger = logging.getLogger("tennenanchor.policy_engine")

DEFAULT_POLICIES_DIR = get_bundled_policies_dir()


class PolicyEngine:
    """
    Executes declarative Boolean Decision Trees / Behavior Trees for desktop actions.
    Eliminates ad-hoc script writing by maintaining structured, self-healing policy graphs.
    """

    def __init__(
        self,
        policies_dir: Optional[Path] = None,
        tracker: Optional[StruggleTracker] = None,
        controller: Optional[Any] = None,
        parser: Optional[Any] = None,
    ) -> None:
        self.policies_dir = policies_dir or DEFAULT_POLICIES_DIR
        self._using_bundled_dir = policies_dir is None
        if not self._using_bundled_dir:
            self.policies_dir.mkdir(parents=True, exist_ok=True)
        self.tracker = tracker or StruggleTracker()
        self.controller = controller
        self.parser = parser
        self._cache: Dict[str, Dict[str, Any]] = {}

    def load_policy(self, policy_id: str) -> Optional[Dict[str, Any]]:
        """Loads policy definition JSON from knowledge/policies/, rejecting path traversal."""
        if not isinstance(policy_id, str) or not policy_id.strip():
            logger.warning("Invalid policy_id: %r", policy_id)
            return None
        if ".." in policy_id or "/" in policy_id or "\\" in policy_id or ":" in policy_id or Path(policy_id).name != policy_id:
            logger.warning("Rejected unsafe policy_id '%s'", policy_id)
            return None

        policies_root = self.policies_dir.resolve()
        policy_file = (policies_root / f"{policy_id}.json").resolve()
        if not policy_file.exists():
            # Try subdirectories or pattern match
            matches = list(self.policies_dir.glob(f"**/{policy_id}.json"))
            if matches:
                policy_file = matches[0].resolve()
            else:
                logger.warning("Policy '%s' not found in %s", policy_id, self.policies_dir)
                return None

        try:
            policy_file.relative_to(policies_root)
        except ValueError:
            logger.warning("Rejected policy path outside policies_dir: %s", policy_file)
            return None

        try:
            data = json.loads(policy_file.read_text(encoding="utf-8"))
            self._cache[policy_id] = {
                "file_path": policy_file,
                "data": data,
                "tree": BehaviorNode.from_dict(data["tree"]),
            }
            return self._cache[policy_id]
        except Exception as e:
            logger.error("Failed to parse policy '%s': %s", policy_id, e)
            return None

    def save_policy(self, policy_id: str) -> bool:
        """Persists updated weights and telemetry counts back to disk."""
        cached = self._cache.get(policy_id)
        if not cached:
            return False

        try:
            policy_file = cached["file_path"]
            data = cached["data"]
            data["tree"] = cached["tree"].to_dict()
            data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            # Never write into bundled read-only package data (e.g. site-packages)
            target_file = policy_file
            try:
                policy_file.resolve().relative_to(BUNDLED_KNOWLEDGE_DIR.resolve())
                user_policies_dir = get_user_data_dir() / "policies"
                user_policies_dir.mkdir(parents=True, exist_ok=True)
                target_file = user_policies_dir / policy_file.name
            except ValueError:
                pass

            temp_path = target_file.with_name(
                f"{target_file.stem}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            temp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            temp_path.replace(target_file)
            return True
        except Exception as e:
            logger.error("Failed to save policy '%s': %s", policy_id, e)
            return False

    def list_policies(self) -> List[Dict[str, Any]]:
        """Lists all registered policies."""
        results = []
        for p in self.policies_dir.glob("**/*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                results.append({
                    "policy_id": data.get("policy_id", p.stem),
                    "name": data.get("name", p.stem),
                    "domain": data.get("domain", "generic"),
                    "description": data.get("description", ""),
                    "file": str(p),
                })
            except Exception:
                pass
        return results

    def execute(
        self,
        policy_id: str,
        params: Optional[Dict[str, Any]] = None,
        hwnd: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Executes a policy tree against the target application.
        Updates branch weights dynamically and records struggles if all branches fail.
        """
        params = params or {}
        entry = self.load_policy(policy_id)
        if not entry:
            return {
                "status": "error",
                "error": f"Policy '{policy_id}' not found.",
                "available_policies": [p["policy_id"] for p in self.list_policies()],
            }

        tree: BehaviorNode = entry["tree"]
        ctx = ExecutionContext(
            params=params,
            hwnd=hwnd,
            controller=self.controller,
            parser=self.parser,
        )

        t0 = time.perf_counter()
        status = tree.tick(ctx)
        dt_ms = (time.perf_counter() - t0) * 1000

        # Persist updated learned weights back to policy JSON
        self.save_policy(policy_id)

        if status == NodeStatus.SUCCESS:
            return {
                "status": "ok",
                "policy_id": policy_id,
                "execution_time_ms": round(dt_ms, 2),
                "telemetry": ctx.telemetry,
                "params": params,
            }
        else:
            # Record failure in friction ledger
            app_name = entry["data"].get("domain", "desktop")
            self.tracker.record(
                app=app_name,
                action=f"policy_{policy_id}",
                category="POLICY_FAILURE",
                symptom=f"All fallback branches failed for policy '{policy_id}' with params {params}",
                severity="high",
            )
            return {
                "status": "error",
                "policy_id": policy_id,
                "error": f"Policy '{policy_id}' failed all fallback branches.",
                "execution_time_ms": round(dt_ms, 2),
                "telemetry": ctx.telemetry,
            }

    @staticmethod
    def format_result(res: Dict[str, Any]) -> str:
        """Formats policy execution results into clean text."""
        policy_id = res.get("policy_id", "")
        if res.get("status") == "ok":
            lines = [
                f"[POLICY EXECUTION SUCCESS: {policy_id}]",
                f"Execution Time : {res.get('execution_time_ms')}ms",
                f"Parameters     : {res.get('params')}",
            ]
            if res.get("telemetry"):
                for t in res["telemetry"]:
                    lines.append(f"  - {t.get('event')}: {t.get('chosen_branch')} ({t.get('latency_ms', 0):.1f}ms)")
            return "\n".join(lines)
        return f"[POLICY EXECUTION FAILED: {policy_id}]\nError: {res.get('error')}"

