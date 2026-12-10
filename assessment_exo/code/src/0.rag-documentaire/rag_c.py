from __future__ import annotations

import argparse

from rag.pipeline import run_rag


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus_path", type=str, default=None, help="Dossier contenant des .txt")
    parser.add_argument("--query", type=str, required=True, help="Question utilisateur")
    parser.add_argument("--chunk_size", type=int, default=900)
    parser.add_argument("--top_k", type=int, default=5)
    parser.add_argument("--model", type=str, default="mistral-large")
    args = parser.parse_args()

    run_rag(
        corpus_path=args.corpus_path,
        query=args.query,
        chunk_size=args.chunk_size,
        top_k=args.top_k,
        model_name=args.model,
    )


if __name__ == "__main__":
    main()
