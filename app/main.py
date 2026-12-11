import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.agent.memory import checkpointer
from app.api.routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open the agent's checkpointer (a small DB pool) at startup; close it at shutdown."""
    with checkpointer() as saver:
        app.state.checkpointer = saver
        yield


app = FastAPI(
    title = "AI Customer Support Agent",
    version = "0.1.0",
    lifespan=lifespan,
    swagger_ui_parameters={
        "displayRequestDuration": True,  # swagger UI will show the duration of each request
    },
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
app.include_router(router)