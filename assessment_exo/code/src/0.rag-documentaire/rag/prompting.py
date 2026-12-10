from __future__ import annotations

import textwrap

from rag.chunking import Chunk


def build_prompt(query: str, retrieved: list[tuple[Chunk, float]]) -> str:
    # Contexte concaténé (top-k) sans traitement structurel
    context_blocks = []
    for ch, score in retrieved:
        block = (
            f"[{ch.chunk_id} | {ch.source} | score={score:.3f}]\n"
            f"{ch.text.strip()}\n"
        )
        context_blocks.append(block)

    context = "\n---\n".join(context_blocks)

    return textwrap.dedent(
        f"""
        Vous êtes un assistant IA. Répondez en français, de manière concise et sûre.
        Utilisez uniquement le CONTEXTE ci-dessous.

        ### CONTEXTE
        {context}

        ### QUESTION
        {query}

        ### RÉPONSE
        """
    ).strip()
