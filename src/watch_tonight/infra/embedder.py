"""The real `Embedder`: `fastembed` `BAAI/bge-small-en-v1.5`, in process (ADR 0007, feat-028).

Queries and films go through the same `embed()`, with no instruction prefix. In `fastembed`
0.9.1, `query_embed()` is that same `embed()` for this model, so spikes 11 and 16 measured
retrieval this way (spec 28). Calling `embed()` says so explicitly; an acceptance test pins it.
"""

import asyncio
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from watch_tonight.infra.settings import DEFAULT_EMBEDDING_CACHE_DIR

MODEL_NAME: Final[str] = "BAAI/bge-small-en-v1.5"
BATCH_SIZE: Final[int] = 64
_WARM_UP_TEXT: Final[str] = "A warm-up sentence, so the first request doesn't pay for it."


class FastEmbedEmbedder:
    """Loads the model (downloading it once into `cache_dir`) and warms it up on creation,
    so build it at startup, like an eager singleton warmed in `IHostedService.StartAsync`."""

    def __init__(
        self,
        cache_dir: Path = DEFAULT_EMBEDDING_CACHE_DIR,
        *,
        threads: int | None = None,
    ) -> None:
        # Imported here, not at the top: `import fastembed` takes seconds on the Windows
        # laptop (feat-028), and the fast tests import this module without loading a model.
        from fastembed import TextEmbedding

        self._model: TextEmbedding = TextEmbedding(
            MODEL_NAME, cache_dir=str(cache_dir), threads=threads
        )
        # One embedding at a time: ONNX Runtime already spreads one call over every core,
        # and the lock keeps the tokenizer out of concurrent use.
        self._lock = threading.Lock()
        self.embed_documents([_WARM_UP_TEXT])

    @property
    def model_name(self) -> str:
        """What films store as `embedding_model`."""
        return MODEL_NAME

    async def embed_query(self, text: str) -> list[float]:
        """Step 3a. The model runs on a worker thread (like `await Task.Run(...)`): the event
        loop is one thread, and a synchronous call would stall every other request meanwhile.
        ONNX Runtime releases the GIL while it computes, so the thread really runs alongside.
        """
        vectors = await asyncio.to_thread(self.embed_documents, [text])
        return vectors[0]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """One unit-length 384-d vector per text, in order (batches of 64)."""
        with self._lock:
            vectors = list(self._model.embed(list(texts), batch_size=BATCH_SIZE))
        # numpy float32 arrays → Python floats: pymongo can't store numpy arrays.
        return [[float(x) for x in vector] for vector in vectors]
