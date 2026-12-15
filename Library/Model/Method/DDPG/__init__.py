"""The DDPG method: actor, critic and agent."""
from Library.Model.Method.DDPG.Actor import ActorNetworkAPI
from Library.Model.Method.DDPG.Critic import CriticNetworkAPI
from Library.Model.Method.DDPG.Agent import DDPGAgentAPI

__all__ = [
    "ActorNetworkAPI",
    "CriticNetworkAPI",
    "DDPGAgentAPI"
]