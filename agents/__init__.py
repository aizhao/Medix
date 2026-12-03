"""
Agents 模块：单体 Agent 与 Swarm 协作、Deep Agent Runtime
"""
from .base_agent import BaseAgent
from .consultation_agent import ConsultationAgent, consult
from .diagnostic_agent import DiagnosticAgent, diagnose
from .research_agent import ResearchAgent, research
from .shared_context import SharedContext, SubTask, Contribution, TaskStatus
from .events import Event, EventType
from .lead_agent import LeadAgent
from .swarm_coordinator import SwarmCoordinator, process_with_swarm

__all__ = [
    'BaseAgent',
    'ConsultationAgent',
    'consult',
    'DiagnosticAgent',
    'diagnose',
    'ResearchAgent',
    'research',
    'SharedContext',
    'SubTask',
    'Contribution',
    'TaskStatus',
    'Event',
    'EventType',
    'LeadAgent',
    'SwarmCoordinator',
    'process_with_swarm',
]
