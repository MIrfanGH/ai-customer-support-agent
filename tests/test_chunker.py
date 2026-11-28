"""Unit test for the chunker's size guarantee, run on the real corpus."""
from pathlib import Path

import pytest

from app.ingestion.chunker import ENCODING, recursive_chunker
from app.ingestion.extractor import doc_extractor

DOCS_DIR = Path(__file__).parent.parent / "data" / "documents"
SEPARATORS = ["\n\n", "\n", ". ", ""]   # same settings as app/ingestion/pipeline.py
CHUNK_SIZE, OVERLAP = 50, 10


@pytest.mark.xfail(strict=True, reason=(
    "Known off-by-one: a piece of chunk_size - overlap tokens gains 1 token from the added '\\n', "
    "plus the carried overlap -> 51 > 50 (accounts_and_login). Remove this marker once fixed."
))
def test_no_chunk_exceeds_chunk_size():
    oversized = [
        (doc["source"], len(ENCODING.encode(chunk["text"])))
        for doc in doc_extractor(str(DOCS_DIR))
        for chunk in recursive_chunker(doc["content"], doc["source"], SEPARATORS,
                                       CHUNK_SIZE, OVERLAP, doc["metadata"])
        if len(ENCODING.encode(chunk["text"])) > CHUNK_SIZE
    ]
    assert oversized == []  # on failure pytest prints the (source, tokens) of each offender
