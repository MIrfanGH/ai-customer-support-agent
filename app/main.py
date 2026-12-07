import logging
from fastapi import FastAPI
from app.api.routes import router

app = FastAPI(
    title = "AI Customer Support Agent",
    version = "0.1.0",
    swagger_ui_parameters={
        "displayRequestDuration": True,  # swagger UI will show the duration of each request
    },
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
app.include_router(router)