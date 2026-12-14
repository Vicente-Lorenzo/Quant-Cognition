from __future__ import annotations

import networkx as nx
from croniter import croniter
from datetime import datetime, timedelta
from typing import Union, TYPE_CHECKING

from Library.Scheduler.Run import RunAPI, RunStatus
from Library.Scheduler.Cycle import CycleAPI
from Library.Scheduler.Workflow import WorkflowAPI
from Library.Utility.Datetime import local_now
from Library.Utility.Typing import MISSING, Missing
from Library.Scheduler.Dependency import DependencyAPI

if TYPE_CHECKING: from Library.Database.Database import DatabaseAPI

class CoordinatorAPI:

    @staticmethod
    def graph(nodes: list, edges: list) -> nx.DiGraph:
        graph = nx.DiGraph()
        graph.add_nodes_from(nodes)
        graph.add_edges_from(edges)
        return graph

    @staticmethod
    def acyclic(nodes: list, edges: list) -> bool:
        return nx.is_directed_acyclic_graph(CoordinatorAPI.graph(nodes, edges))

    @staticmethod
    def fits(workflow: Union[str, None], task: Union[str, None], *, samples: int = 6, zone: Union[str, None, Missing] = MISSING) -> bool:
        if not workflow or not task: return True
        cron = croniter(workflow, local_now(zone))
        start = cron.get_next(datetime)
        for _ in range(samples):
            stop = cron.get_next(datetime)
            if croniter(task, start - timedelta(seconds=1)).get_next(datetime) >= stop: return False
            start = stop
        return True

    @staticmethod
    def sequenced(workflows: list[dict]) -> list[dict]:
        """Orders workflows so that each one comes after the workflow it runs after, and by identifier otherwise."""
        rows = {workflow["UID"]: workflow for workflow in workflows}
        graph = CoordinatorAPI.graph(list(rows), [(workflow["After"], uid) for uid, workflow in rows.items() if workflow.get("After") in rows])
        return [rows[uid] for uid in nx.lexicographical_topological_sort(graph)]

    @staticmethod
    def held(db: DatabaseAPI, workflow: dict) -> Union[str, None]:
        upstream = workflow.get("After")
        if not upstream: return None
        row = db.first(schema=WorkflowAPI.Schema, table=WorkflowAPI.Table, condition='"UID" = :uid:', parameters={"uid": upstream})
        if row is None or row["Enabled"] is False: return None
        cycle = db.first(schema=CycleAPI.Schema, table=CycleAPI.Table, condition='"WID" = :wid:', order='"StartedAt" DESC NULLS LAST', parameters={"wid": upstream})
        return upstream if cycle is not None and cycle["Status"] in RunAPI.Open else None

    @staticmethod
    def _clear_(status: Union[str, None], waits: bool, tolerates: bool) -> bool:
        if not tolerates and status in (RunStatus.Failure.name, RunStatus.Halted.name): return False
        if waits and not tolerates: return status == RunStatus.Success.name
        if waits: return status in RunAPI.Ended
        return True

    @staticmethod
    def gates(rows: dict) -> tuple[dict, dict]:
        return {uid: row["Waits"] is not False for uid, row in rows.items()}, {uid: row["Tolerates"] is not False for uid, row in rows.items()}

    @staticmethod
    def eligible(nodes: list, edges: list, status: dict, *, waits: Union[dict, None] = None, tolerates: Union[dict, None] = None) -> list:
        graph = CoordinatorAPI.graph(nodes, edges)
        waits, tolerates = waits or {}, tolerates or {}
        return [node for node in nodes if status.get(node) is None and all(CoordinatorAPI._clear_(status.get(predecessor), waits.get(node, True), tolerates.get(node, True)) for predecessor in graph.predecessors(node))]

    @staticmethod
    def edges(db: DatabaseAPI, wid: str) -> list:
        return [(row["Predecessor"], row["Successor"]) for row in db.records(schema=DependencyAPI.Schema, table=DependencyAPI.Table, condition='"WID" = :wid:', parameters={"wid": wid})]

    @staticmethod
    def link(db: DatabaseAPI, wid: str, predecessor: str, successor: str, by: str = "Scheduler") -> Union[DependencyAPI, None]:
        edges = CoordinatorAPI.edges(db, wid) + [(predecessor, successor)]
        nodes = list({node for edge in edges for node in edge})
        if not CoordinatorAPI.acyclic(nodes, edges): return None
        dependency = DependencyAPI(WID=wid, Predecessor=predecessor, Successor=successor, db=db)
        dependency.save(by=by)
        return dependency