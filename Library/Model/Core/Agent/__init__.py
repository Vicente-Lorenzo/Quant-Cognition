"""The agent base classes: abstract, on-policy and off-policy."""
from Library.Model.Core.Agent.Agent import AgentAPI
from Library.Model.Core.Agent.OnPolicy import OnPolicyAgentAPI
from Library.Model.Core.Agent.OffPolicy import OffPolicyAgentAPI

__all__ = [
    "AgentAPI",
    "OnPolicyAgentAPI",
    "OffPolicyAgentAPI"
]