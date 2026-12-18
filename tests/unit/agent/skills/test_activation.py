from __future__ import annotations

from k8s_incident_agent.agent.skills.activation import build_chat_skill_runtime


class EmptyRegistry:
    def list_tools(self):
        return []

    def to_llm_tools(self):
        return []

    def get(self, name):
        return None


def test_chat_skill_runtime_is_disabled_by_default() -> None:
    assert build_chat_skill_runtime(EmptyRegistry()) is None
