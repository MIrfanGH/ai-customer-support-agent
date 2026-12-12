"""
LangGraph agent for POST /agent/ask: agent -> tools -> agent ... until a text reply,
the step limit, or a tool or OpenAI failure (the last two escalate to a ticket).

One step = one agent-node run = one LLM call. At most MAX_STEPS per request.
With a checkpointer, each request is one turn of a conversation saved under its thread_id.
"""

import json
import logging
from typing import TypedDict
from uuid import UUID, uuid4

from langgraph.graph import END, START, StateGraph
from openai import APIError

from app.agent.schemas import AgentAskResponse
from app.agent.tools import AGENT_TOOLS, make_tools
from app.config import settings
from app.llm.client import client
from app.llm.messages import ESCALATION_MESSAGE
from app.llm.prompts import AGENT_SYSTEM_PROMPT
from app.ticket.service import create_ticket

MAX_STEPS = 5
logger = logging.getLogger(__name__)  # "app.agent.graph"


class AgentState(TypedDict):
    """The agent graph's state, passed between nodes and saved by the checkpointer after every step.
    Only messages carry over to the next turn; run_agent resets the other fields."""
    query: str               # this turn's user question, used as Ticket.query
    messages: list[dict]     # OpenAI-format history of the whole conversation: system, user, assistant, tool
    steps: int               # agent-node runs so far (= LLM calls)
    sources: list[str]       # doc names returned by search_docs, deduplicated
    ticket_id: int | None    # set by the create_ticket tool or the escalate node
    error: str | None        # "tool failure: ..." or "LLM failure: ..."; set when a tool or the LLM call raises
    answer: str | None       # final text reply; cleared by the escalate node


def agent_node(state: AgentState) -> dict:
    """Call the LLM once; store its reply as a plain dict and count the step.
    An OpenAI error is recorded (only APIError; other exceptions are bugs and still raise)."""
    try:
        response = client.chat.completions.create(
            model=settings.llm_model,
            messages=state["messages"],
            tools=AGENT_TOOLS,
            temperature=0.0,
        )
    except APIError as e:
        logger.warning("step %d LLM call failed: %s", state["steps"] + 1, e)
        return {"steps": state["steps"] + 1, "error": f"LLM failure: {type(e).__name__}"}
    msg = response.choices[0].message
    reply = {"role": "assistant", "content": msg.content}
    if msg.tool_calls:
        reply["tool_calls"] = [
            {"id": c.id, "type": "function",
             "function": {"name": c.function.name, "arguments": c.function.arguments}}
            for c in msg.tool_calls
        ]
    return {
        "messages": state["messages"] + [reply],
        "steps": state["steps"] + 1,
        "answer": None if msg.tool_calls else msg.content,
    }


def route_after_agent(state: AgentState) -> str:
    if state["error"]:
        return "escalate"           # the LLM call itself failed
    if not state["messages"][-1].get("tool_calls"):
        return END                  # final answer, kept even on the last step
    if state["steps"] >= MAX_STEPS:
        return "escalate"
    return "tools"


def route_after_tools(state: AgentState) -> str:
    return "escalate" if state["error"] else "agent"


def build_graph(db, top_k: int, checkpointer=None):
    """Compile the graph with tools and ticket creation bound to this request's DB session.
    With a checkpointer, LangGraph saves the state after every step."""
    tools = make_tools(db, top_k)

    def tools_node(state: AgentState) -> dict:
        """Run every tool call from the last reply; any exception stops and records the error."""
        messages, updates = list(state["messages"]), {}
        for call in state["messages"][-1]["tool_calls"]:
            name = call["function"]["name"]
            logger.info("step %d tool call: %s %s", state["steps"], name, call["function"]["arguments"])  # before the try, so failing calls are logged too
            try:
                args = json.loads(call["function"]["arguments"])
                content, update = tools[name](args, {**state, **updates})
            except Exception as e:  # any tool error, bugs included, becomes a ticket (S00); the traceback goes to the log
                logger.exception("step %d tool %s failed", state["steps"], name)
                return {"error": f"tool failure: {name}: {e}", **updates}
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
            updates.update(update)
        return {"messages": messages, **updates}

    def escalate_node(state: AgentState) -> dict:
        """Create a ticket for a step-limit, tool-failure or LLM-failure stop, unless one already exists."""
        if state["ticket_id"] is not None:
            return {"answer": None}
        reason = (f"agent {state['error']}" if state["error"]   # "agent tool failure: ..." / "agent LLM failure: ..."
                  else f"agent step limit reached ({MAX_STEPS})")
        ticket = create_ticket(db, query=state["query"], reason=reason,
                               retrieved_sources=state["sources"])
        return {"ticket_id": ticket.id, "answer": None}

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_node("escalate", escalate_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route_after_agent, ["tools", "escalate", END])
    graph.add_conditional_edges("tools", route_after_tools, ["agent", "escalate"])
    graph.add_edge("escalate", END)
    return graph.compile(checkpointer=checkpointer)


def repair_history(messages: list[dict], ticket_id: int | None) -> list[dict]:
    """Make a saved thread valid for OpenAI before the next question.

    A turn that ends in the escalate node (step limit or tool failure) leaves an assistant
    message whose tool calls never got replies, which OpenAI rejects. Drop it, and record
    the escalation the user was told about.
    """
    if not messages[-1].get("tool_calls"):
        return messages
    messages = messages[:-1]
    if ticket_id is not None:
        messages.append({"role": "assistant", "content": f"Escalated to a human. Ticket ID: {ticket_id}."})
    return messages


def run_agent(db, query: str, top_k: int = 5, thread_id: UUID | None = None,
              checkpointer=None) -> AgentAskResponse:
    """HTTP-free entry point: run one turn and map the final state to the response.

    With a checkpointer the turn continues the saved thread (a new one when thread_id is None).
    Without one, every call is a fresh single-turn conversation, as before.
    """
    graph = build_graph(db, top_k, checkpointer)
    messages, config = [{"role": "system", "content": AGENT_SYSTEM_PROMPT}], None
    if checkpointer is not None:
        thread_id = str(thread_id or uuid4())
        config = {"configurable": {"thread_id": thread_id}}
        saved = graph.get_state(config).values  # {} for a new thread
        if saved:
            messages = repair_history(saved["messages"], saved["ticket_id"])
    state = graph.invoke({  # per-turn fields start fresh; only messages carry over
        "query": query,
        "messages": messages + [{"role": "user", "content": query}],
        "steps": 0,
        "sources": [],
        "ticket_id": None,
        "error": None,
        "answer": None,
    }, config)
    ticket_id = state["ticket_id"]
    return AgentAskResponse(
        escalated=ticket_id is not None,
        answer=state["answer"],
        sources=state["sources"],
        ticket_id=ticket_id,
        steps=state["steps"],
        message=ESCALATION_MESSAGE.format(ticket_id=ticket_id) if ticket_id is not None else None,
        thread_id=thread_id if config else None,
    )
