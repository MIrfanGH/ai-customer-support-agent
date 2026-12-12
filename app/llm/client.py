from openai import OpenAI
from app.config import settings

# Seconds per attempt before an OpenAI call fails. The SDK default is 10 minutes, which would tie up a
# worker on a hung call; the SDK still retries a failed call twice with backoff before raising.
OPENAI_TIMEOUT = 30.0

# This file is used to instantiate the OpenAI client with the API key from the settings.
# Keeps the client instantiation separate from the rest of the code, making it easier to manage and test.
client = OpenAI(api_key=settings.openai_api_key, timeout=OPENAI_TIMEOUT)