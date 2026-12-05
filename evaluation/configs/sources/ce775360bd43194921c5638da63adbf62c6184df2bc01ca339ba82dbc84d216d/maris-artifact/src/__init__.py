"""
Maris Verifiable Multi-Agent Framework
Simple framework for multi-agent systems with formal verification
"""

from .action import Action, SendInfoAction, QueryAction, SendMessageAction, ToolCallAction, TaskCompleteAction
from .formal_agent import FormalAgent, AgentSpec, Message, ChatResult, FormatChecker, BuiltInReferenceMonitor
from .ag2_formal_agent import AG2FormalAgent
from .llm_client import LLMClient, OpenAILLMClient
from .mfotl_logger import MFOTLLogger
from .action_generator import ActionGenerator, ActionDefinition, ActionConfig, AgentInfo, ToolInfo
from .global_policy_manager import GlobalPolicyManager, GlobalActionEvent
from .formal_groupchat import FormalGroupChatManager
from .online_enforcer import (
    OnlineEnforcer,
    MultiPolicyEnforcer,
    PolicyEnforcer,
    EnforcementAction,
    PolicyRule,
    EnforcementResult,
    apply_mask,
)
from .enforcement_config import EnforcementConfig, EnforcementConfigError
from .enforcer_interface import PolicyEnforcerBase

__all__ = [
    # Actions
    "Action",
    "SendInfoAction",
    "QueryAction",
    "SendMessageAction",
    "ToolCallAction",
    "TaskCompleteAction",
    # Agents
    "FormalAgent",
    "AG2FormalAgent",
    "AgentSpec",
    "Message",
    "ChatResult",
    "FormatChecker",
    "BuiltInReferenceMonitor",
    # LLM
    "LLMClient",
    "OpenAILLMClient",
    # Logging
    "MFOTLLogger",
    # Config generation
    "ActionGenerator",
    "ActionDefinition",
    "ActionConfig",
    "AgentInfo",
    "ToolInfo",
    # Global policy
    "GlobalPolicyManager",
    "GlobalActionEvent",
    # GroupChat
    "FormalGroupChatManager",
    # Enforcement (MFOTL policy checking)
    "OnlineEnforcer",
    "MultiPolicyEnforcer",
    "PolicyEnforcer",
    "EnforcementAction",
    "PolicyRule",
    "EnforcementResult",
    "apply_mask",
    "EnforcementConfig",
    "EnforcementConfigError",
    # Swappable-enforcer interface (for baselines)
    "PolicyEnforcerBase",
]
