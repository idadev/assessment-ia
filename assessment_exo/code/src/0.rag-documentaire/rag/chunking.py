from __future__ import annotations

from dataclasses import dataclass

from rag.data import Document


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    source: str
    text: str
    start_char: int
    end_char: int


def chunk_text_fixed_size(doc: Document, chunk_size: int = 900) -> list[Chunk]:
    """
    Découpe un document en segments de taille fixe (caractères).
    """
    chunks: list[Chunk] = []
    txt = doc.text.strip()
    if not txt:
        return chunks

    idx = 0
    k = 0
    while idx < len(txt):
        piece = txt[idx : idx + chunk_size]
        chunk_id = f"{doc.doc_id}__CH_{k:04d}"
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                doc_id=doc.doc_id,
                title=doc.title,
                source=doc.source,
                text=piece,
                start_char=idx,
                end_char=min(idx + chunk_size, len(txt)),
            )
        )
        idx += chunk_size  # pas d'overlap
        k += 1

    return chunks


def build_chunks(docs: list[Document], chunk_size: int) -> list[Chunk]:
    all_chunks: list[Chunk] = []
    for d in docs:
        all_chunks.extend(chunk_text_fixed_size(d, chunk_size=chunk_size))
    return all_chunks
