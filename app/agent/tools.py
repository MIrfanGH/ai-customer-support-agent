import json
from pathlib import Path

from app.agent.schemas import CreateTicketArgs, SearchDocsArgs, TicketStatusArgs
from app.config import settings
from app.retrieval.vector_store import VectorStore
from app.ticket.service import create_ticket, get_ticket

NO_DOCS_MESSAGE = "No relevant docs found."


def tool_schema(name: str, description: str, args_model) -> dict:
    """OpenAI tool definition with parameters generated from a Pydantic model."""
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": args_model.model_json_schema()}}


AGENT_TOOLS = [
    tool_schema("search_docs", "Search the support docs. Returns matching doc text and source names.", SearchDocsArgs),
    tool_schema("create_ticket", "Escalate to a human support agent by creating a ticket.", CreateTicketArgs),
    tool_schema("get_ticket_status", "Look up the status of an existing ticket by its ID.", TicketStatusArgs),
]


def make_tools(db, top_k: int) -> dict:
    """
    Tool implementations bound to this request's DB session.
    Each takes (args, state) and returns (content for the LLM, state updates).
    Errors are not caught here: the tools node turns them into an escalation.
    """

    def search_docs(args: dict, state: dict) -> tuple[str, dict]:
        query = SearchDocsArgs.model_validate(args).query
        chunks = VectorStore(db).search(query, top_k=top_k)
        top_score = chunks[0]["score"] if chunks else 0.0

        if not chunks or top_score < settings.retrieval_threshold:
            return NO_DOCS_MESSAGE, {}
        found = [{"source": Path(c["source"]).stem, "text": c["content"]} for c in chunks]
        sources = list(dict.fromkeys(state["sources"] + [f["source"] for f in found]))
        return json.dumps(found), {"sources": sources}

    def create_ticket_tool(args: dict, state: dict) -> tuple[str, dict]:
        a = CreateTicketArgs.model_validate(args)
        ticket = create_ticket(db, query=state["query"], reason=a.reason,
                               summary=a.summary, retrieved_sources=state["sources"])
        return f"Ticket {ticket.id} created.", {"ticket_id": ticket.id}

    def get_ticket_status(args: dict, state: dict) -> tuple[str, dict]:
        ticket = get_ticket(db, TicketStatusArgs.model_validate(args).ticket_id)
        if ticket is None:
            return "Ticket not found.", {}
        # No status column exists and nothing closes tickets, so every stored ticket is open.
        return json.dumps({"ticket_id": ticket.id, "status": "open",
                           "created_at": ticket.created_at.isoformat()}), {}

    return {"search_docs": search_docs, "create_ticket": create_ticket_tool,
            "get_ticket_status": get_ticket_status}
