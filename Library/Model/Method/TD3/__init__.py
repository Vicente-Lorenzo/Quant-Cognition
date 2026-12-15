"""The TD3 method: actor, critic and agent."""
from Library.Model.Method.TD3.Actor import TD3ActorNetworkAPI
from Library.Model.Method.TD3.Critic import TD3CriticNetworkAPI
from Library.Model.Method.TD3.Agent import TD3AgentAPI

__all__ = [
    "TD3ActorNetworkAPI",
    "TD3CriticNetworkAPI",
    "TD3AgentAPI"
]