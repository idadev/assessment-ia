from __future__ import annotations

from rag.data import load_corpus
from rag.chunking import build_chunks
from rag.embeddings import EmbeddingModel, VectorIndex
from rag.prompting import build_prompt
from rag.llm import MistralClient
from rag.evaluation import evaluate_pipeline


def run_rag(
    corpus_path: str | None,
    query: str,
    chunk_size: int = 900,
    top_k: int = 5,
    model_name: str = "mistral-large",
) -> None:
    docs = load_corpus(corpus_path)
    chunks = build_chunks(docs, chunk_size=chunk_size)

    embedder = EmbeddingModel()
    chunk_texts = [c.text for c in chunks]
    embeddings = embedder.embed(chunk_texts)

    index = VectorIndex(chunks, embeddings)

    q_vec = embedder.embed([query])[0]
    retrieved = index.search(q_vec, top_k=top_k)

    prompt = build_prompt(query, retrieved)
    llm = MistralClient(model_name=model_name)
    answer = llm.generate(prompt, max_tokens=400, temperature=0.2)

    print("\n====================")
    print("RÉPONSE")
    print("====================")
    print(answer)

    # "Évaluation" rapide du système (prototype)
    eval_report = evaluate_pipeline(
        queries=[
            query,
            "Quelles obligations de documentation sont mentionnées ?",
            "Comment gérer l'incertitude dans une réponse ?",
        ],
        index=index,
        embedder=embedder,
        top_k=top_k,
    )

    print("\n====================")
    print("ÉVALUATION (PROTOTYPE)")
    print("====================")
    for k, v in eval_report.items():
        print(f"{k}: {v}")

    # Hypothèse: si les métriques montent, le système est prêt à être étendu.
    print("\n[INFO] Prototype jugé satisfaisant si avg_keyword_hit_rate >= 0.6.")
