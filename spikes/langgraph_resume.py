"""Pause a synthetic review and resume it in another process with upgraded state."""

import argparse
import os
from typing import NotRequired, TypedDict

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.conninfo import conninfo_to_dict
from pydantic import BaseModel, StrictBool


class State(TypedDict):
    case_id: str
    approved: NotRequired[bool]


class UpgradedState(State):
    review_version: NotRequired[int]


class Review(BaseModel):
    approved: StrictBool


def build_graph(checkpointer, *, upgraded: bool):
    def await_approval(state: State):
        review = interrupt({"case_id": state["case_id"]}, response_schema=Review)
        result: dict[str, bool | int] = {"approved": review.approved}
        if upgraded:
            result["review_version"] = 2
        return result

    graph = StateGraph(UpgradedState if upgraded else State)
    graph.add_node("await_approval", await_approval)
    graph.add_edge(START, "await_approval")
    graph.add_edge("await_approval", END)
    return graph.compile(checkpointer=checkpointer)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("pause", "resume"))
    parser.add_argument("thread_id")
    args = parser.parse_args()
    dsn = os.environ["AUTOOPS_SPIKE_DSN"]
    target = conninfo_to_dict(dsn)
    if target.get("host") != "127.0.0.1" or target.get("dbname") != "autoops":
        parser.error("use a disposable loopback autoops database")
    config = {"configurable": {"thread_id": args.thread_id}}
    paused_case = {"case_id": "SYN-REVIEW"}
    with PostgresSaver.from_conn_string(dsn) as saver:
        if args.step == "pause":
            saver.setup()
            graph = build_graph(saver, upgraded=False)
            graph.invoke(paused_case, config)
            checkpoint = graph.get_state(config)
            if checkpoint.next != ("await_approval",) or checkpoint.values != paused_case:
                raise RuntimeError("Expected a pending review checkpoint")
            if not checkpoint.tasks or not checkpoint.tasks[0].interrupts:
                raise RuntimeError("The review interrupt is missing")
            print("Paused a synthetic case at await_approval.")
        else:
            graph = build_graph(saver, upgraded=True)
            result = graph.invoke(Command(resume={"approved": True}), config)
            if result.get("approved") is not True or result.get("review_version") != 2:
                raise RuntimeError("Resume did not preserve state across the additive schema upgrade")
            print("Resumed the paused review in a new process with additive state.")


if __name__ == "__main__":
    main()
