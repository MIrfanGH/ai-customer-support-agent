from pydantic import BaseModel, Field


class SearchDocsArgs(BaseModel):
    query: str = Field(min_length=1, description="What to search the support docs for")


class CreateTicketArgs(BaseModel):
    reason: str = Field(description="Why a human is needed")
    summary: str = Field(description="Short summary of the user's issue")


class TicketStatusArgs(BaseModel):
    ticket_id: int = Field(description="ID of an existing ticket")


class AgentAskResponse(BaseModel):
    """Response model for the /agent/ask endpoint."""
    escalated: bool                    # True when a ticket was created
    answer: str | None = None
    sources: list[str] = []            # docs search_docs returned (retrieved, not cited)
    ticket_id: int | None = None
    steps: int                         # LLM calls used
    message: str | None = None         # escalation message when escalated
