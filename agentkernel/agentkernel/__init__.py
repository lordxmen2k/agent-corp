"""Agent Corp's in-house agent kernel.

A long-lived asyncio agent with a ReAct loop, an in-process message bus,
append-only audit log, and JSON-on-disk state persistence.

Public surface:
    Agent, AgentConfig
    Message, MessageKind
    Task, TaskState
    MessageBus
    ModelClient (abstract)
    Meter
    tool registry helpers
"""

from .message import Message, MessageKind
from .task import Task, TaskState
from .bus import MessageBus
from .agent import Agent, AgentConfig
from .state import StateStore
from .meter import Meter
from .model_client import ModelClient, ModelResponse, ToolCall, MockModelClient, RealModelClient
from .tools import Tool, tool, BUILTIN_TOOLS
from . import prompts
from . import task_flow
from . import stall
from . import drafts
from . import pools

__version__ = "0.1.0"

__all__ = [
    "Message", "MessageKind",
    "Task", "TaskState",
    "MessageBus",
    "Agent", "AgentConfig",
    "StateStore",
    "Meter",
    "ModelClient", "ModelResponse", "ToolCall", "MockModelClient", "RealModelClient",
    "Tool", "tool", "BUILTIN_TOOLS",
    "prompts",
    "task_flow",
    "stall",
    "drafts",
]
