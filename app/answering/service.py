import logging
from pathlib import Path

from openai import APIError

from app.llm.llm_utils import LLMToolCallError, call_llm_with_tools
from app.retrieval.context import build_context
from app.retrieval.vector_store import VectorStore
from app.config import settings
from app.ticket.service import create_ticket
from app.llm.client import client
from app.llm.prompts import RAG_TOOLS_SYSTEM_PROMPT
from app.llm.schemas import AskResponse
from app.llm.tools import TOOLS
from app.llm.messages import ESCALATION_MESSAGE, LOW_RETRIEVAL_MESSAGE, ANSWER_QUERY_MESSAGE

MAX_TOOL_ATTEMPTS = 3
logger = logging.getLogger(__name__)  # "app.answering.service"


def escalate_on_failure(db, query: str, reason: str, error: Exception,
                        top_score: float | None = None, sources: list[str] | None = None) -> AskResponse:
    """Log an OpenAI or tool-call failure and hand the query to a human, instead of returning a 500."""
    logger.warning("%s: %s", reason, error)
    ticket = create_ticket(session=db, query=query, reason=reason, retrieved_sources=sources)
    return AskResponse(
        escalated=True,
        top_score=top_score,
        ticket_id=ticket.id,
        message=ESCALATION_MESSAGE.format(ticket_id=ticket.id),
    )


def chunks_to_sources(used_chunks: list[int], chunks: list[dict]) -> list[str]:
    """Map the LLM's [n] chunk numbers to deduplicated source names (order kept, out-of-range dropped)."""
    return list(dict.fromkeys(
        Path(chunks[i - 1]["source"]).stem for i in used_chunks if 1 <= i <= len(chunks)))


def answer_or_escalate(db, query:str, top_k:int=5) -> AskResponse:

    """ 
    HTTP free function that answer from retrieved docs, or escalate to a human ticket.

    Gate 1: top retrieval score below settings.retrieval_threshold -> ticket, no LLM call.
    Gate 2: LLM must call answer_query or escalate_to_human; escalation -> ticket.
    Side effect: may insert a Ticket via `db`. No FastAPI dependencies.
    An OpenAI error (embedding or chat) or no valid tool call also becomes a ticket, not an exception.
    Only those are caught: any other exception is a bug in our code and still surfaces as a 500.
    """

    vs = VectorStore(db)
    try:
        chunks = vs.search(query, top_k=top_k)
    except APIError as e:  # the query embedding failed, so there is no score to report
        return escalate_on_failure(db, query, f"embedding failed: {type(e).__name__}", e)

    top_score = chunks[0]["score"] if chunks else 0.0

    # Gate 1 — deterministic, pre-LLM , if the retrieval confidence is too low, we escalate to a human and create a ticket
    if not chunks or top_score < settings.retrieval_threshold:
        ticket = create_ticket(session=db, query=query, reason= "low retrieval confidence")

        return AskResponse(
            escalated=True,
            top_score=round(top_score, 3),
            ticket_id=ticket.id,
            message=LOW_RETRIEVAL_MESSAGE.format(ticket_id=ticket.id)
        )

    context_str = build_context(chunks)
    user_message = f"Query: {query}\n\n context: {context_str}"

    # This is where the LLM is called and forced to decide whether to answer the query or escalate to a human.
    # If the LLM fails to call a tool, retry up to max_retries times.  Returns tool-name and validated args
    sources = [chunk["source"] for chunk in chunks]
    try:
        tool_name, args = call_llm_with_tools(
            client = client,
            system_prompt = RAG_TOOLS_SYSTEM_PROMPT,
            user_message = user_message,
            tools = TOOLS,
            max_retries = MAX_TOOL_ATTEMPTS
        )
    except APIError as e:
        return escalate_on_failure(db, query, f"LLM call failed: {type(e).__name__}", e,
                                   round(top_score, 3), sources)
    except LLMToolCallError as e:
        return escalate_on_failure(db, query, f"no valid tool call after {MAX_TOOL_ATTEMPTS} attempts", e,
                                   round(top_score, 3), sources)

    # Gate 2 — LLM decision, if the LLM decides to escalate to a human, we create a ticket with the reason and summary provided by the LLM
    if tool_name == "escalate_to_human":
        ticket = create_ticket(
            session= db,
            query=query, 
            reason= args.reason,
            summary= args.summary,
            retrieved_sources = sources,
        )
        return AskResponse(
            escalated=True,
            top_score=round(top_score, 3),
            ticket_id=ticket.id,
            answer=args.summary,
            message=ESCALATION_MESSAGE.format(ticket_id=ticket.id)
        )

    # name == "answer_query"
    return AskResponse(
        escalated=False,
        top_score=round(top_score, 3),
        answer=args.answer,
        sources_used=chunks_to_sources(args.used_chunks, chunks),
        message=ANSWER_QUERY_MESSAGE
    )



    
