"""Bounded multi-step workflow chain persistence and execution engine."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from .agent_runner import AgentMode
from .db import connect_db
from .policy_audit import (
    PolicyAuditStore,
    PolicyDecision,
    evaluate_tool_policy,
    resolve_permission_level,
)
from .project_memory import ProjectMemory

MAX_LOOP_ITERATIONS = 100
MAX_WORKFLOW_DEPTH = 5
MAX_STEPS_EXECUTED = 500
MAX_CHAIN_STEPS = 50
VALID_STEP_TYPES = ("prompt", "tool", "condition", "loop", "memory_save")
VALID_OPERATORS = ("contains", "not_contains", "equals", "not_equals", "truthy", "falsy")
VALID_MODES: tuple[AgentMode, ...] = ("coding", "readonly", "chat")

SAFE_WORKFLOW_TOOLS = frozenset({
    "repo_map",
    "parse_test_output",
    "search_sessions",
    "search_project_memory",
    "ast_preview",
    "rtk_filter",
    "codemode_search",
})

_VAR_PATTERN = re.compile(r"\{\{(\w+)\}\}")
_IDENT_PATTERN = re.compile(r"^\w+$")
_FALSY_STRINGS = frozenset({"", "0", "false", "no", "none", "null"})


def interpolate_template(template: str, variables: Mapping[str, str]) -> str:
    """Replace `{{var_name}}` placeholders in a single pass without recursive expansion."""
    if not isinstance(template, str):
        raise ValueError("Template must be a string.")
    return _VAR_PATTERN.sub(lambda match: str(variables.get(match.group(1), "")), template)


def _interpolate_value(value: Any, variables: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        return interpolate_template(value, variables)
    if isinstance(value, list):
        return [_interpolate_value(item, variables) for item in value]
    if isinstance(value, dict):
        return {k: _interpolate_value(v, variables) for k, v in value.items()}
    return value


def evaluate_condition(
    source: str,
    operator: str,
    value: str,
    variables: Mapping[str, str],
) -> bool:
    """Evaluate a declarative workflow condition against current runtime variables."""
    if operator not in VALID_OPERATORS:
        raise ValueError(f"operator must be one of {VALID_OPERATORS}.")
    if not isinstance(source, str):
        raise ValueError("condition source must be a string.")
    if not isinstance(value, str):
        raise ValueError("condition value must be a string.")

    if "{{" in source:
        lhs = interpolate_template(source, variables)
    elif source in variables:
        lhs = str(variables[source])
    elif _IDENT_PATTERN.match(source):
        lhs = ""
    else:
        lhs = source

    rhs = interpolate_template(value, variables)

    if operator == "contains":
        return rhs in lhs
    if operator == "not_contains":
        return rhs not in lhs
    if operator == "equals":
        return lhs == rhs
    if operator == "not_equals":
        return lhs != rhs
    is_truthy = lhs.strip().casefold() not in _FALSY_STRINGS
    if operator == "truthy":
        return is_truthy
    return not is_truthy


def _normalize_variables(variables: Mapping[str, str] | None) -> dict[str, str]:
    if variables is None:
        return {}
    if not isinstance(variables, Mapping):
        raise ValueError("variables must be an object mapping variable names to strings.")
    if len(variables) > 50:
        raise ValueError("variables may contain at most 50 entries.")
    normalized: dict[str, str] = {}
    for key, val in variables.items():
        if not isinstance(key, str) or not _IDENT_PATTERN.match(key):
            raise ValueError(f"Invalid variable name {key!r}; use word characters only.")
        if not isinstance(val, str):
            raise ValueError(f"Variable {key!r} value must be a string.")
        if len(val) > 8000:
            raise ValueError(f"Variable {key!r} value exceeds 8000 characters.")
        normalized[key] = val
    return normalized


def validate_workflow_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate step schemas, unique IDs, jump/body targets, and loop cycle/depth bounds."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_CHAIN_STEPS:
        raise ValueError(f"steps must be a list of 1..{MAX_CHAIN_STEPS} step objects.")

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    step_by_id: dict[str, dict[str, Any]] = {}

    for index, raw in enumerate(steps):
        if not isinstance(raw, dict):
            raise ValueError(f"Step at index {index} must be an object.")
        step_id = raw.get("id")
        if not isinstance(step_id, str) or not 1 <= len(step_id.strip()) <= 64:
            raise ValueError(f"Step at index {index} must have a non-empty 'id' of 1..64 characters.")
        step_id = step_id.strip()
        if step_id in seen_ids:
            raise ValueError(f"Duplicate step id '{step_id}'.")
        seen_ids.add(step_id)

        step_type = raw.get("type")
        if step_type not in VALID_STEP_TYPES:
            raise ValueError(f"Step '{step_id}' has invalid type {step_type!r}; expected one of {VALID_STEP_TYPES}.")

        step = dict(raw)
        step["id"] = step_id

        if step_type == "prompt":
            prompt = step.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError(f"Prompt step '{step_id}' requires a non-empty 'prompt' string.")
            if "system_instruction" in step and step["system_instruction"] is not None:
                if not isinstance(step["system_instruction"], str):
                    raise ValueError(f"Prompt step '{step_id}' system_instruction must be a string.")
        elif step_type == "tool":
            tool_name = step.get("tool_name")
            if not isinstance(tool_name, str) or not tool_name.strip():
                raise ValueError(f"Tool step '{step_id}' requires a non-empty 'tool_name' string.")
            step["tool_name"] = tool_name.strip()
            arguments = step.get("arguments")
            if arguments is not None and not isinstance(arguments, dict):
                raise ValueError(f"Tool step '{step_id}' arguments must be an object.")
            step["arguments"] = dict(arguments) if arguments is not None else {}
        elif step_type == "condition":
            source = step.get("source")
            operator = step.get("operator")
            value = step.get("value", "")
            if not isinstance(source, str) or not source.strip():
                raise ValueError(f"Condition step '{step_id}' requires a non-empty 'source' string.")
            if operator not in VALID_OPERATORS:
                raise ValueError(f"Condition step '{step_id}' operator must be one of {VALID_OPERATORS}.")
            if not isinstance(value, str):
                raise ValueError(f"Condition step '{step_id}' value must be a string.")
            step["value"] = value
            for field in ("then_step_id", "else_step_id"):
                target = step.get(field)
                if target is not None:
                    if not isinstance(target, str) or not target.strip():
                        raise ValueError(f"Condition step '{step_id}' {field} must be a non-empty string or null.")
                    if target.strip() == step_id:
                        raise ValueError(f"Condition step '{step_id}' cannot branch directly to itself.")
                    step[field] = target.strip()
        elif step_type == "loop":
            body_ids = step.get("body_step_ids")
            if not isinstance(body_ids, list) or not body_ids:
                raise ValueError(f"Loop step '{step_id}' requires a non-empty 'body_step_ids' list.")
            cleaned_body: list[str] = []
            for bid in body_ids:
                if not isinstance(bid, str) or not bid.strip():
                    raise ValueError(f"Loop step '{step_id}' body_step_ids must contain non-empty strings.")
                cleaned_body.append(bid.strip())
            step["body_step_ids"] = cleaned_body
            max_iter = step.get("max_iterations", MAX_LOOP_ITERATIONS)
            if isinstance(max_iter, bool) or not isinstance(max_iter, int) or max_iter < 1:
                raise ValueError(f"Loop step '{step_id}' max_iterations must be a positive integer.")
            step["max_iterations"] = max_iter
            cond = step.get("condition")
            if cond is not None:
                if not isinstance(cond, dict):
                    raise ValueError(f"Loop step '{step_id}' condition must be an object.")
                if not isinstance(cond.get("source"), str) or not cond["source"].strip():
                    raise ValueError(f"Loop step '{step_id}' condition requires a non-empty 'source'.")
                if cond.get("operator") not in VALID_OPERATORS:
                    raise ValueError(f"Loop step '{step_id}' condition operator must be one of {VALID_OPERATORS}.")
                if not isinstance(cond.get("value", ""), str):
                    raise ValueError(f"Loop step '{step_id}' condition value must be a string.")
            elif "source" in step or "operator" in step:
                if not isinstance(step.get("source"), str) or not step["source"].strip():
                    raise ValueError(f"Loop step '{step_id}' requires a non-empty 'source'.")
                if step.get("operator") not in VALID_OPERATORS:
                    raise ValueError(f"Loop step '{step_id}' operator must be one of {VALID_OPERATORS}.")
                if not isinstance(step.get("value", ""), str):
                    raise ValueError(f"Loop step '{step_id}' value must be a string.")
        elif step_type == "memory_save":
            title = step.get("title")
            content = step.get("content")
            if not isinstance(title, str) or not title.strip():
                raise ValueError(f"memory_save step '{step_id}' requires a non-empty 'title' string.")
            if not isinstance(content, str) or not content.strip():
                raise ValueError(f"memory_save step '{step_id}' requires a non-empty 'content' string.")
            if "source" in step and step["source"] is not None and not isinstance(step["source"], str):
                raise ValueError(f"memory_save step '{step_id}' source must be a string.")

        normalized.append(step)
        step_by_id[step_id] = step

    # Second pass: verify target references exist.
    for step in normalized:
        sid = step["id"]
        if step["type"] == "condition":
            for field in ("then_step_id", "else_step_id"):
                target = step.get(field)
                if target is not None and target not in step_by_id:
                    raise ValueError(f"Condition step '{sid}' references unknown {field} '{target}'.")
        elif step["type"] == "loop":
            for bid in step["body_step_ids"]:
                if bid not in step_by_id:
                    raise ValueError(f"Loop step '{sid}' references unknown body_step_id '{bid}'.")

    # Third pass: detect cycles, excessive nesting depth, and cross-boundary condition jumps in loop bodies.
    for step in normalized:
        if step["type"] != "loop":
            continue
        loop_id = step["id"]
        body_set = set(step["body_step_ids"])
        for bid in step["body_step_ids"]:
            body_step = step_by_id[bid]
            if body_step["type"] != "condition":
                continue
            for field in ("then_step_id", "else_step_id"):
                target = body_step.get(field)
                if target is not None and target not in body_set:
                    raise ValueError(
                        f"Condition step '{bid}' inside loop '{loop_id}' cannot jump to "
                        f"{field} '{target}' outside the loop's body_step_ids."
                    )

    def _check_loop_depth(loop_id: str, stack: set[str], depth: int) -> None:
        if depth > MAX_WORKFLOW_DEPTH:
            raise ValueError(
                f"Nested loop depth exceeds MAX_WORKFLOW_DEPTH ({MAX_WORKFLOW_DEPTH}) at step '{loop_id}'."
            )
        loop_step = step_by_id[loop_id]
        for bid in loop_step["body_step_ids"]:
            if bid in stack:
                raise ValueError(f"Cycle detected in loop body_step_ids involving '{bid}'.")
            child = step_by_id[bid]
            if child["type"] == "loop":
                stack.add(bid)
                _check_loop_depth(bid, stack, depth + 1)
                stack.remove(bid)

    for step in normalized:
        if step["type"] == "loop":
            sid = step["id"]
            _check_loop_depth(sid, {sid}, 1)

    return normalized


class WorkflowChainStore:
    """SQLite-backed store for validated multi-step workflow chains."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS workflow_chains (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    steps_json TEXT NOT NULL,
                    variables_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                )
            """)

    @contextmanager
    def _connect(self):
        with closing(connect_db(self.path)) as db, db:
            yield db

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "mode": row["mode"],
            "steps": json.loads(row["steps_json"]),
            "variables": json.loads(row["variables_json"]),
            "updated_at": row["updated_at"],
        }

    def save(
        self,
        name: str,
        steps: list[dict[str, Any]],
        description: str = "",
        mode: str = "readonly",
        variables: dict[str, str] | None = None,
        chain_id: str | None = None,
    ) -> dict[str, Any]:
        cleaned_name = (name or "").strip()
        cleaned_desc = (description or "").strip()
        if not 1 <= len(cleaned_name) <= 100:
            raise ValueError("name must have 1..100 characters.")
        if len(cleaned_desc) > 1000:
            raise ValueError("description must have at most 1000 characters.")
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}.")

        validated_steps = validate_workflow_steps(steps)
        validated_vars = _normalize_variables(variables)
        updated_at = int(time.time())
        steps_json = json.dumps(validated_steps, separators=(",", ":"))
        variables_json = json.dumps(validated_vars, separators=(",", ":"))

        with self._connect() as db:
            if chain_id is None:
                resolved_id = f"chain-{uuid4().hex[:12]}"
                db.execute(
                    """
                    INSERT INTO workflow_chains
                        (id, name, description, mode, steps_json, variables_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (resolved_id, cleaned_name, cleaned_desc, mode, steps_json, variables_json, updated_at),
                )
            else:
                resolved_id = chain_id.strip()
                cur = db.execute(
                    """
                    UPDATE workflow_chains
                    SET name = ?, description = ?, mode = ?, steps_json = ?, variables_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (cleaned_name, cleaned_desc, mode, steps_json, variables_json, updated_at, resolved_id),
                )
                if cur.rowcount == 0:
                    raise KeyError(resolved_id)

        return {
            "id": resolved_id,
            "name": cleaned_name,
            "description": cleaned_desc,
            "mode": mode,
            "steps": validated_steps,
            "variables": validated_vars,
            "updated_at": updated_at,
        }

    def get(self, chain_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                """
                SELECT id, name, description, mode, steps_json, variables_json, updated_at
                FROM workflow_chains
                WHERE id = ?
                """,
                (chain_id,),
            ).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def list(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT id, name, description, mode, steps_json, variables_json, updated_at
                FROM workflow_chains
                ORDER BY updated_at DESC, name ASC, id ASC
                """
            ).fetchall()
            return [self._row_to_dict(row) for row in rows]

    def delete(self, chain_id: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM workflow_chains WHERE id = ?", (chain_id,)).rowcount == 1


def _extract_loop_condition(step: dict[str, Any]) -> tuple[str, str, str] | None:
    cond = step.get("condition")
    if isinstance(cond, dict):
        return (str(cond["source"]), str(cond["operator"]), str(cond.get("value", "")))
    if "source" in step and "operator" in step:
        return (str(step["source"]), str(step["operator"]), str(step.get("value", "")))
    return None


async def execute_workflow_chain(
    chain: dict[str, Any],
    *,
    runtime_variables: Mapping[str, str] | None = None,
    workspace: str | None = None,
    prompt_runner: Callable[[str, str], Awaitable[str]],
    tool_runner: Callable[[str, dict[str, Any]], Awaitable[str]],
    project_memory: ProjectMemory | None = None,
    policy_audit: PolicyAuditStore | None = None,
    approved_tools: frozenset[str] = frozenset(),
    max_steps: int = MAX_STEPS_EXECUTED,
) -> dict[str, Any]:
    """Execute a validated workflow chain with strict step, loop, depth, and policy bounds."""
    mode = chain.get("mode", "readonly")
    if mode not in VALID_MODES:
        raise ValueError(f"mode must be one of {VALID_MODES}.")

    steps = validate_workflow_steps(chain.get("steps", []))
    variables = _normalize_variables(chain.get("variables"))
    if runtime_variables:
        variables.update(_normalize_variables(runtime_variables))
    variables.setdefault("last_output", "")

    effective_max_steps = min(max(1, int(max_steps)), MAX_STEPS_EXECUTED)
    step_by_id = {step["id"]: step for step in steps}
    step_index_by_id = {step["id"]: idx for idx, step in enumerate(steps)}
    loop_body_ids = {
        bid
        for step in steps
        if step["type"] == "loop"
        for bid in step.get("body_step_ids", [])
    }

    steps_executed = 0
    results: list[dict[str, Any]] = []

    def _fail(error: str, detail: str, failed_step_id: str) -> dict[str, Any]:
        return {
            "status": "failed",
            "error": error,
            "detail": detail,
            "failed_step_id": failed_step_id,
            "steps_executed": steps_executed,
            "results": results,
            "variables": dict(variables),
        }

    async def _run_step(step: dict[str, Any], depth: int) -> tuple[dict[str, Any] | None, str | None]:
        """Run one step. Returns `(failure_payload_or_none, jump_target_step_id_or_none)`."""
        nonlocal steps_executed
        sid = step["id"]

        if depth > MAX_WORKFLOW_DEPTH:
            return _fail("max_depth_exceeded", f"Exceeded MAX_WORKFLOW_DEPTH ({MAX_WORKFLOW_DEPTH}).", sid), None
        if steps_executed >= effective_max_steps:
            return _fail("step_budget_exceeded", f"Exceeded step budget ({effective_max_steps}).", sid), None

        steps_executed += 1
        step_type = step["type"]

        if step_type == "prompt":
            rendered_prompt = interpolate_template(step["prompt"], variables)
            raw_inst = step.get("system_instruction") or step.get("instruction") or ""
            rendered_inst = interpolate_template(raw_inst, variables) if raw_inst else ""
            output = str(await prompt_runner(rendered_prompt, rendered_inst))
            variables["last_output"] = output
            variables[f"step_{sid}"] = output
            results.append({"step_id": sid, "type": "prompt", "status": "ok", "output": output})
            return None, None

        if step_type == "tool":
            tool_name = step["tool_name"]
            rendered_args = _interpolate_value(step.get("arguments") or {}, variables)
            policy_args = (
                {**rendered_args, "workspace": workspace}
                if workspace and not rendered_args.get("workspace")
                else rendered_args
            )
            route = "workflow_chain" if tool_name in SAFE_WORKFLOW_TOOLS else "sdk_tool"
            decision = evaluate_tool_policy(tool_name, policy_args, mode=mode, route=route)
            level = resolve_permission_level(tool_name, decision)

            if level == "deny":
                if policy_audit is not None:
                    policy_audit.record_safe(decision)
                return _fail("policy_denied", decision.reason, sid), None

            if level == "ask" and tool_name not in approved_tools:
                if policy_audit is not None:
                    policy_audit.record_safe(
                        PolicyDecision(
                            "deny",
                            "deny_approval_required",
                            f"Tool '{tool_name}' requires explicit approval in {mode} mode.",
                            decision.route,
                            decision.tool_name,
                            decision.mode,
                            decision.timestamp,
                        )
                    )
                return (
                    _fail(
                        "approval_required",
                        f"Tool '{tool_name}' requires explicit approval in {mode} mode.",
                        sid,
                    ),
                    None,
                )

            if policy_audit is not None:
                policy_audit.record_safe(decision)
            output = str(await tool_runner(tool_name, rendered_args))
            variables["last_output"] = output
            variables[f"step_{sid}"] = output
            results.append({"step_id": sid, "type": "tool", "tool_name": tool_name, "status": "ok", "output": output})
            return None, None

        if step_type == "condition":
            matched = evaluate_condition(step["source"], step["operator"], step.get("value", ""), variables)
            target_id = step.get("then_step_id") if matched else step.get("else_step_id")
            variables[f"step_{sid}"] = "true" if matched else "false"
            results.append(
                {
                    "step_id": sid,
                    "type": "condition",
                    "status": "ok",
                    "matched": matched,
                    "next_step_id": target_id,
                }
            )
            return None, target_id

        if step_type == "loop":
            body_ids: list[str] = step["body_step_ids"]
            max_iter = min(int(step.get("max_iterations", MAX_LOOP_ITERATIONS)), MAX_LOOP_ITERATIONS)
            loop_cond = _extract_loop_condition(step)
            iterations = 0

            while iterations < max_iter:
                if loop_cond is not None and not evaluate_condition(*loop_cond, variables):
                    break
                iterations += 1
                variables[f"loop_{sid}_iteration"] = str(iterations)
                body_idx = 0
                body_pos = {bid: i for i, bid in enumerate(body_ids)}
                while body_idx < len(body_ids):
                    body_step = step_by_id[body_ids[body_idx]]
                    failure, jump_target = await _run_step(body_step, depth + 1)
                    if failure is not None:
                        return failure, None
                    if jump_target is not None and jump_target in body_pos:
                        body_idx = body_pos[jump_target]
                    else:
                        body_idx += 1

            variables[f"step_{sid}"] = variables.get("last_output", "")
            results.append({"step_id": sid, "type": "loop", "status": "ok", "iterations": iterations})
            return None, None

        if step_type == "memory_save":
            if project_memory is None or not workspace:
                return (
                    _fail(
                        "workspace_required",
                        "memory_save step requires a workspace and configured ProjectMemory.",
                        sid,
                    ),
                    None,
                )
            title = interpolate_template(step["title"], variables)
            content = interpolate_template(step["content"], variables)
            source = interpolate_template(
                step.get("source") or f"workflow_chain:{chain.get('id', 'inline')}",
                variables,
            )
            try:
                memory_id = project_memory.save(workspace, title, content, source)
            except ValueError as exc:
                return _fail("memory_save_failed", str(exc), sid), None
            variables["last_output"] = memory_id
            variables[f"step_{sid}"] = memory_id
            results.append(
                {
                    "step_id": sid,
                    "type": "memory_save",
                    "status": "ok",
                    "memory_id": memory_id,
                    "title": title,
                }
            )
            return None, None

        return _fail("invalid_step_type", f"Unsupported step type '{step_type}'.", sid), None

    idx = 0
    jumped = False
    while idx < len(steps):
        current = steps[idx]
        if not jumped and current["id"] in loop_body_ids:
            idx += 1
            continue
        jumped = False
        failure, jump_target = await _run_step(current, 0)
        if failure is not None:
            return failure
        if jump_target is not None:
            idx = step_index_by_id[jump_target]
            jumped = True
        else:
            idx += 1

    return {
        "status": "ok",
        "steps_executed": steps_executed,
        "results": results,
        "variables": dict(variables),
        "last_output": variables.get("last_output", ""),
    }
