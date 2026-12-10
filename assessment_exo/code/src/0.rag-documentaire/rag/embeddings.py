from __future__ import annotations

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from rag.chunking import Chunk


class EmbeddingModel:
    """
    Modèle d'embedding.
    Note: on utilise TF-IDF comme représentation dense et on l'appelle "embedding"
    pour uniformiser les interfaces avec un futur modèle plus avancé.
    """

    def __init__(self) -> None:
        # Paramètres volontairement génériques
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            max_features=50000,
            ngram_range=(1, 2),
        )
        self.is_fitted = False

    def fit(self, texts: list[str]) -> None:
        self.vectorizer.fit(texts)
        self.is_fitted = True

    def embed(self, texts: list[str]) -> np.ndarray:
        if not self.is_fitted:
            # Fit-on-the-fly pour simplifier l'usage en prototype
            self.fit(texts)
        mat = self.vectorizer.transform(texts)
        return mat.toarray().astype(np.float32)


class VectorIndex:
    def __init__(self, chunks: list[Chunk], embeddings: np.ndarray) -> None:
        self.chunks = chunks
        self.embeddings = embeddings  # shape: (n_chunks, dim)

    def search(self, query_vec: np.ndarray, top_k: int = 5) -> list[tuple[Chunk, float]]:
        sims = cosine_similarity(self.embeddings, query_vec.reshape(1, -1)).reshape(-1)
        idxs = np.argsort(-sims)[:top_k]
        return [(self.chunks[i], float(sims[i])) for i in idxs]
