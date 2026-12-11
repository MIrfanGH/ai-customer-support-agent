from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.llm.schemas import AskRequest


class SearchDocsArgs(BaseModel):
    query: str = Field(min_length=1, description="What to search the support docs for")


class CreateTicketArgs(BaseModel):
    reason: str = Field(description="Why a human is needed")
    summary: str = Field(description="Short summary of the user's issue")


class TicketStatusArgs(BaseModel):
    ticket_id: int = Field(description="ID of an existing ticket")


class AgentAskRequest(AskRequest):
    """Request model for /agent/ask: an /ask request plus the conversation to continue."""
    # Swagger's prefilled body leaves out thread_id, so "Try it out" starts a new conversation
    # (otherwise everyone gets Swagger's placeholder UUID and shares one thread).
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"query": "How do I reset my password?", "top_k": 5}]}
    )
    thread_id: UUID | None = None    # send it with the next question to continue a conversation; None for a new conversation


class AgentAskResponse(BaseModel):
    """Response model for the /agent/ask endpoint."""
    escalated: bool                    # True when a ticket was created
    answer: str | None = None
    sources: list[str] = []            # docs search_docs returned (retrieved, not cited)
    ticket_id: int | None = None
    steps: int                         # LLM calls used
    message: str | None = None         # escalation message when escalated
    thread_id: UUID | None = None      # send it with the next question to continue
