"""AIOpsLab runtime adapters for start/recover/cancel/submit and restricted shell."""

from __future__ import annotations

from typing import Any, Mapping

from k8s_incident_agent.actions.executors.base import (
    ExecutorRejected,
    ExecutorRequest,
    ExecutorResult,
    redact_executor_output,
)
from k8s_incident_agent.actions.policy import ActionPolicy
from k8s_incident_agent.actions.registry import build_default_action_registry


_CAPABILITY_BY_ACTION = {
    "start_lab_run": "start",
    "recover_lab_run": "recover",
    "cancel_lab_run": "cancel",
    "execute_lab_shell": "exec_shell",
    "submit_benchmark_detection": "submit",
    "submit_benchmark_localization": "submit",
    "submit_benchmark_analysis": "submit",
    "submit_benchmark_mitigation": "submit",
}


class AIOpsLabActionExecutor:
    def __init__(
        self,
        runtime: Any,
        *,
        policy: ActionPolicy | None = None,
        registry: Any | None = None,
    ) -> None:
        self.runtime = runtime
        self.policy = policy or ActionPolicy()
        self.registry = registry or build_default_action_registry()

    async def execute(self, request: ExecutorRequest) -> ExecutorResult:
        self._assert_session_binding(request)
        handlers = {
            "start_lab_run": self._start,
            "recover_lab_run": self._recover,
            "cancel_lab_run": self._cancel,
            "execute_lab_shell": self._shell,
            "submit_benchmark_detection": self._submit,
            "submit_benchmark_localization": self._submit,
            "submit_benchmark_analysis": self._submit,
            "submit_benchmark_mitigation": self._submit,
        }
        handler = handlers.get(request.action_name)
        if handler is None:
            raise ExecutorRejected(f"unsupported aiopslab action {request.action_name!r}")
        return await handler(request)

    async def _start(self, request: ExecutorRequest) -> ExecutorResult:
        problem_id = str(
            request.arguments.get("problem_id")
            or request.arguments.get("scenario_id")
            or ""
        )
        if not problem_id:
            raise ExecutorRejected("start_lab_run requires a problem or scenario id")
        if hasattr(self.runtime, "start_experiment"):
            lab_run_id = (
                request.arguments.get("lab_run_id")
                or (request.preconditions or {}).get("lab_run_id")
                or request.arguments.get("runtime_run_id")
                or f"lab-run-{problem_id}"
            )
            app_id = (
                request.arguments.get("application_id")
                or (request.preconditions or {}).get("application_id")
                or (
                    "hotel-reservation"
                    if "hotel_res" in problem_id
                    else "social-network"
                    if "social_network" in problem_id
                    else "hotel-reservation"
                )
            )
            generation = int(
                request.arguments.get("target_generation")
                or (request.preconditions or {}).get("target_generation")
                or 1
            )
            payload = await self.runtime.start_experiment(
                lab_run_id=str(lab_run_id),
                problem_id=problem_id,
                application_id=str(app_id),
                target_generation=generation,
                metadata={"action": request.action_name},
            )
            return self._changed(
                request,
                payload,
                {
                    "problem_id": problem_id,
                    "application_id": str(app_id),
                    "lab_run_id": str(lab_run_id),
                },
            )
        payload = await self.runtime.start(problem_id)
        return self._changed(request, payload, {"problem_id": problem_id})

    async def _recover(self, request: ExecutorRequest) -> ExecutorResult:
        run_id = _runtime_run_id(request)
        if hasattr(self.runtime, "recover_experiment"):
            payload = await self.runtime.recover_experiment(run_id)
        else:
            payload = await self.runtime.recover(run_id)
        return self._changed(request, payload, {"runtime_run_id": run_id})

    async def _cancel(self, request: ExecutorRequest) -> ExecutorResult:
        run_id = _runtime_run_id(request)
        if hasattr(self.runtime, "cancel_experiment"):
            payload = await self.runtime.cancel_experiment(run_id)
        else:
            payload = await self.runtime.cancel(run_id)
        return self._changed(request, payload, {"runtime_run_id": run_id})

    async def _shell(self, request: ExecutorRequest) -> ExecutorResult:
        command = str(request.arguments.get("command") or "")
        namespace = request.session_namespace or (
            request.target.namespace if request.target is not None else None
        )
        decision = self.policy.validate_lab_command(command, session_namespace=namespace)
        if not decision.allowed:
            raise ExecutorRejected("command is not normalized")
        run_id = _optional_run_id(request)
        timeout = request.arguments.get("timeout_seconds")
        if not hasattr(self.runtime, "exec_shell"):
            raise ExecutorRejected("runtime shell capability is absent")
        payload = await self.runtime.exec_shell(run_id, command, timeout_seconds=timeout)
        return self._changed(request, payload, {"command": command})

    async def _submit(self, request: ExecutorRequest) -> ExecutorResult:
        definition = self.registry.get(request.action_name, request.action_version)
        arguments = definition.arguments_schema.model_validate(dict(request.arguments))
        run_id = _optional_run_id(request)
        if not hasattr(self.runtime, "submit"):
            raise ExecutorRejected("runtime submit capability is absent")
        payload = await self.runtime.submit(run_id, arguments.model_dump())
        return self._changed(request, payload, {"submission": request.action_name})

    def _assert_session_binding(self, request: ExecutorRequest) -> None:
        required = _CAPABILITY_BY_ACTION.get(request.action_name)
        if required and request.session_capabilities and required not in request.session_capabilities:
            raise ExecutorRejected("advertised session capability is absent")
        if request.action_name in {
            "execute_lab_shell",
            "recover_lab_run",
            "cancel_lab_run",
        }:
            namespace = request.session_namespace or (
                request.target.namespace if request.target is not None else None
            )
            if not namespace:
                raise ExecutorRejected("namespace binding is absent")

    def _changed(
        self,
        request: ExecutorRequest,
        payload: Mapping[str, Any] | None,
        changed_fields: dict[str, Any],
    ) -> ExecutorResult:
        output = redact_executor_output(payload or {})
        identity = {
            "kind": "AIOpsLabRun",
            "name": str(
                (payload or {}).get("run_id")
                or request.arguments.get("runtime_run_id")
                or request.action_name
            ),
        }
        return ExecutorResult(
            changed=True,
            identity=identity,
            changed_fields=redact_executor_output(changed_fields),
            output=output if isinstance(output, dict) else {"result": output},
        )


def _runtime_run_id(request: ExecutorRequest) -> str:
    run_id = _optional_run_id(request)
    if not run_id:
        raise ExecutorRejected("runtime_run_id is required")
    return run_id


def _optional_run_id(request: ExecutorRequest) -> str | None:
    value = request.arguments.get("runtime_run_id") or request.arguments.get("lab_run_id")
    if value:
        return str(value)
    return None
