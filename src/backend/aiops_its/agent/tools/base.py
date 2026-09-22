"""Base contracts and registry for standardized agent tools.

Follows Chapter 2 principles of DEVOPS_AI_AGENT_SYNTHESIS:
1. Names follow standard verb_noun naming.
2. Structured Pydantic descriptions for LLM tool selection.
3. Safe execution with structured error reporting (no unhandled exceptions).
4. Full compatibility with LiteLLM / OpenAI function calling schemas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Literal, Optional, Type
from pydantic import BaseModel

from aiops_its.rca.evidence import EvidenceItem


@dataclass
class ToolResult:
    """Structured output returned by any AgentTool execution."""

    status: str  # "success" | "empty" | "error"
    summary: str
    data: Any = None
    evidence_items: List[EvidenceItem] = field(default_factory=list)
    error: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "summary": self.summary,
            "data": self.data,
            "evidence_count": len(self.evidence_items),
            "evidence_ids": [item.id for item in self.evidence_items],
            "error": self.error,
        }


class AgentTool:
    """Base class for all agent operational tools."""

    name: str = ""
    description: str = ""
    args_schema: Type[BaseModel]
    mode: Literal["read", "write"] = "read"

    async def execute(self, **kwargs: Any) -> ToolResult:
        raise NotImplementedError("Subclasses must implement execute()")

    async def safe_execute(self, **kwargs: Any) -> ToolResult:
        """Safely execute the tool, wrapping any failure into a structured result."""
        try:
            validated_args = self.args_schema(**kwargs)
            return await self.execute(**validated_args.model_dump())
        except Exception as exc:
            return ToolResult(
                status="error",
                summary=f"Failed to execute tool {self.name}: {str(exc)[:256]}",
                error=str(exc),
            )

    def to_llm_schema(self) -> Dict[str, Any]:
        """Convert tool definition to standard OpenAI/LiteLLM function schema."""
        parameters = self.args_schema.model_json_schema()
        # Remove title and description from top-level schema if present
        parameters.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }


class ToolRegistry:
    """Registry managing available investigation and action tools."""

    def __init__(self, tools: Optional[List[AgentTool]] = None):
        self._tools: Dict[str, AgentTool] = {}
        if tools:
            for tool in tools:
                self.register(tool)

    def register(self, tool: AgentTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[AgentTool]:
        return self._tools.get(name)

    def list_tools(self) -> List[AgentTool]:
        return list(self._tools.values())

    def to_llm_tools(self) -> List[Dict[str, Any]]:
        return [tool.to_llm_schema() for tool in self._tools.values()]

    async def execute(self, name: str, **kwargs: Any) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(
                status="error",
                summary=f"Tool '{name}' is not registered.",
                error=f"ToolNotFound: {name}",
            )
        return await tool.safe_execute(**kwargs)
