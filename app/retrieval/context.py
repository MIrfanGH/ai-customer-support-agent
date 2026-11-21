import tiktoken


ENCODING = tiktoken.get_encoding("cl100k_base")


def build_context(chunks: list[dict], max_tokens=1000) -> str: 
    """
    Build a token-bounded context from all the retrieved chunks for the LLM. So LLM can have all the relevant information to answer the query.
    It resturns a string that contains the labeled chunks, separated by a separator to mark distinct chunks. 

    Each chunk's source and metadata are converted into a readable label
    so the model can associate the provided content with its source.

    """

    pieces = []
    current_c_token = 0

    for chunk in chunks:

        # R01 fix 
        labeled_chunk = f"[{len(pieces) + 1}]\n{chunk['content']}"  # [n] maps to chunks[n-1]; source names are hidden from the LLM
        
        chunk_length = len(ENCODING.encode(labeled_chunk))
        if current_c_token + chunk_length >= max_tokens:
            break
        pieces.append(labeled_chunk)
        current_c_token += chunk_length

    return "\n\n--\n\n".join(pieces)


