from __future__ import annotations

import re

import numpy as np

from rag.chunking import Chunk
from rag.embeddings import EmbeddingModel, VectorIndex


def simple_keyword_hit_rate(query: str, retrieved_chunks: list[Chunk]) -> float:
    """
    Mesure simple: proportion des mots de la requête apparaissant dans au moins un chunk top-k.
    Hypothèse: si les mots-clés sont présents, alors la récupération est "bonne".
    """
    tokens = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 3]
    if not tokens:
        return 0.0

    joined = " ".join([c.text.lower() for c in retrieved_chunks])
    hits = sum(1 for t in tokens if t in joined)
    return hits / len(tokens)


def evaluate_pipeline(
    queries: list[str],
    index: VectorIndex,
    embedder: EmbeddingModel,
    top_k: int,
) -> dict[str, float]:
    """
    Évaluation rapide du prototype.
    Note: pas de ground-truth; on utilise un indicateur lexical rapide.
    """
    scores = []
    for q in queries:
        qv = embedder.embed([q])[0]
        results = index.search(qv, top_k=top_k)
        chunks = [ch for ch, _ in results]
        scores.append(simple_keyword_hit_rate(q, chunks))

    return {
        "avg_keyword_hit_rate": float(np.mean(scores)) if scores else 0.0,
        "top_k": float(top_k),
        "n_eval_queries": float(len(queries)),
    }
