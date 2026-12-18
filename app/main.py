import logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from app.agent.memory import checkpointer
from app.api.routes import router

CHAT_PAGE = Path(__file__).parent / "static" / "chat.html"  # next to this file, whatever the working directory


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


@app.get("/", include_in_schema=False)  # a page, not an API endpoint, so it stays out of Swagger
def chat_page():
    """Serve the browser chat page, which talks to /agent/ask."""
    return FileResponse(CHAT_PAGE)