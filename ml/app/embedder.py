from __future__ import annotations

import logging
import os
from pathlib import Path
from time import perf_counter

# PyTorch and FAISS both link libomp.dylib on macOS — set this before either loads
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# Import torch before faiss to let torch initialize its BLAS first
import torch
import numpy as np
from transformers import AutoModel, AutoTokenizer
import faiss

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).parent.parent / "cache"
INDEX_PATH = CACHE_DIR / "index.faiss"

MODEL_NAME = "Qwen/Qwen3-Embedding-0.6B"
EMBEDDING_DIM = 1024
MAX_SEQ_LEN = 512
BATCH_SIZE = 64

# Asymmetric retrieval: queries use a task instruction, documents do not
QUERY_INSTRUCTION = (
    "Instruct: Retrieve relevant government procurement procedures "
    "for the given supplier product\nQuery: "
)


def _detect_device() -> str:
    # MPS conflicts with FAISS (both use Apple Accelerate framework → segfault)
    # CPU is safe and fast enough on M-series chips with AMX acceleration
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def _last_token_pool(
    last_hidden_states: torch.Tensor,
    attention_mask: torch.Tensor,
) -> torch.Tensor:
    """Qwen3-Embedding uses the last non-padding token as the pooled representation."""
    left_padding = attention_mask[:, -1].sum() == attention_mask.shape[0]
    if left_padding:
        return last_hidden_states[:, -1]
    seq_lengths = attention_mask.sum(dim=1) - 1
    batch_size = last_hidden_states.shape[0]
    return last_hidden_states[
        torch.arange(batch_size, device=last_hidden_states.device),
        seq_lengths,
    ]


class QwenEmbedder:
    def __init__(self) -> None:
        self._device = _detect_device()
        # float16 causes segfault on MPS with Qwen3; float32 is safe everywhere
        self._dtype = torch.float16 if self._device == "cuda" else torch.float32
        self._tokenizer: AutoTokenizer | None = None
        self._model: AutoModel | None = None
        self.index: faiss.Index | None = None

    def preload(self) -> None:
        logger.info("Loading %s on device=%s dtype=%s", MODEL_NAME, self._device, self._dtype)
        t0 = perf_counter()
        self._tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME, padding_side="left")
        self._model = AutoModel.from_pretrained(
            MODEL_NAME,
            dtype=self._dtype,
        ).to(self._device)
        self._model.eval()
        logger.info("Model loaded in %.1fs", perf_counter() - t0)

    @torch.inference_mode()
    def _encode_batch(self, texts: list[str]) -> np.ndarray:
        encoded = self._tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=MAX_SEQ_LEN,
            return_tensors="pt",
        ).to(self._device)
        output = self._model(**encoded)
        embeddings = _last_token_pool(output.last_hidden_state, encoded["attention_mask"])
        embeddings = torch.nn.functional.normalize(embeddings, p=2, dim=1)
        return embeddings.cpu().to(torch.float32).numpy()

    def encode_documents(self, texts: list[str]) -> np.ndarray:
        """Encode procurement documents (no instruction prefix)."""
        parts: list[np.ndarray] = []
        total = len(texts)
        for start in range(0, total, BATCH_SIZE):
            batch = texts[start: start + BATCH_SIZE]
            parts.append(self._encode_batch(batch))
            if start % (BATCH_SIZE * 50) == 0 and start > 0:
                logger.info("Encoding docs: %d/%d (%.0f%%)", start, total, 100 * start / total)
        return np.vstack(parts)

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        """Encode seller product queries (with task instruction prefix)."""
        prefixed = [QUERY_INSTRUCTION + t for t in texts]
        parts: list[np.ndarray] = []
        for start in range(0, len(prefixed), BATCH_SIZE):
            parts.append(self._encode_batch(prefixed[start: start + BATCH_SIZE]))
        return np.vstack(parts)

    def build_or_load_index(self, search_texts: list[str], data_mtime: float) -> None:
        """Load FAISS index from cache, or encode documents and build it."""
        CACHE_DIR.mkdir(exist_ok=True)

        cache_valid = (
            INDEX_PATH.exists()
            and INDEX_PATH.stat().st_mtime > data_mtime
        )

        if cache_valid:
            logger.info("Loading FAISS index from cache")
            t0 = perf_counter()
            self.index = faiss.read_index(str(INDEX_PATH))
            logger.info("Index loaded in %.1fs (%d vectors)", perf_counter() - t0, self.index.ntotal)
            return

        logger.info("Encoding %d procurement documents (first run, will be cached)...", len(search_texts))
        t0 = perf_counter()
        embeddings = self.encode_documents(search_texts)
        elapsed = perf_counter() - t0
        logger.info(
            "Encoded %d docs in %.1fs (%.0f docs/sec)",
            len(search_texts), elapsed, len(search_texts) / max(elapsed, 1),
        )

        self.index = faiss.IndexFlatIP(EMBEDDING_DIM)
        self.index.add(embeddings)
        faiss.write_index(self.index, str(INDEX_PATH))
        logger.info("FAISS index built and saved (%d vectors)", self.index.ntotal)

    def search(self, query_embeddings: np.ndarray, top_k: int = 50) -> tuple[np.ndarray, np.ndarray]:
        """
        Search the FAISS index.

        Returns:
            scores:  (N, top_k) float32 — cosine similarities
            indices: (N, top_k) int64   — row positions in procurement_df
        """
        if self.index is None:
            raise RuntimeError("FAISS index not ready — call build_or_load_index() first")
        return self.index.search(query_embeddings, top_k)
