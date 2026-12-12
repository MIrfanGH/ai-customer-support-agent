from openai import OpenAI
from app.config import settings
from app.llm.client import OPENAI_TIMEOUT



client = OpenAI(api_key=settings.openai_api_key, timeout=OPENAI_TIMEOUT)


def get_embedding(text: list[str]):
    response = client.embeddings.create(
            input=text,
            model=settings.embedding_model,
      )
    return [d.embedding for d in response.data]  # return lsit of vectors, 1 vector for each text input 
 