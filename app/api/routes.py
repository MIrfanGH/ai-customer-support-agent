from app.db.session import get_db
from fastapi import APIRouter, Depends, Request
from app.answering.service import answer_or_escalate
from app.llm.schemas import AskResponse, AskRequest
from app.agent.graph import run_agent
from app.agent.schemas import AgentAskRequest, AgentAskResponse


router = APIRouter()


@router.post("/ask", response_model=AskResponse)
def ask_query(req: AskRequest, db=Depends(get_db)):
    """Answer a support question from the docs, or escalate it to a human ticket."""
    return answer_or_escalate(query=req.query, top_k=req.top_k, db=db)


@router.post("/agent/ask", response_model=AgentAskResponse)
def agent_ask(req: AgentAskRequest, request: Request, db=Depends(get_db)):
    """Answer with the LangGraph agent (search docs, create or look up tickets), or escalate.
    Send the returned thread_id with the next question to continue the conversation."""
    return run_agent(db=db, query=req.query, top_k=req.top_k, thread_id=req.thread_id,
                     checkpointer=request.app.state.checkpointer) # Pass the checkpointer to the agent for state management


    
