from __future__ import annotations

import os
from dataclasses import dataclass

@dataclass
class Document:
    doc_id: str
    title: str
    text: str
    source: str  # ex: "BOFiP", "Code monétaire", "Note interne", etc.


def _default_corpus() -> list[Document]:
    # Corpus jouet (fallback) pour exécution locale sans fichiers externes.
    # Dans un vrai projet, on chargerait des PDF / HTML / DOCX prétraités.
    return [
        Document(
            doc_id="DOC_001",
            title="Note — Procédure de contrôle interne (extrait)",
            source="Interne",
            text=(
                "Lorem Ipsum dolor sit amet, consectetur adipiscing elit."
            ),
        ),
        Document(
            doc_id="DOC_002",
            title="Extrait — Cadre prudentiel et exigences de documentation",
            source="Réglementaire",
            text=(
                "Lorem Ipsum dolor sit amet, consectetur adipiscing elit."
            ),
        ),
        Document(
            doc_id="DOC_003",
            title="Mémo — Bonnes pratiques de réponse aux questions juridiques",
            source="Interne",
            text=(
                "Lorem Ipsum dolor sit amet, consectetur adipiscing elit."
            ),
        ),
    ]


def load_corpus(path: str | None) -> list[Document]:
    """
    Charge un corpus depuis un répertoire (txt) si fourni, sinon fallback jouet.
    Format attendu si path est fourni:
      - un dossier contenant des .txt (un fichier = un document)
    """
    if not path:
        return _default_corpus()

    if not os.path.isdir(path):
        # Fallback robuste
        return _default_corpus()

    docs: list[Document] = []
    for fname in sorted(os.listdir(path)):
        if not fname.lower().endswith(".txt"):
            continue
        fpath = os.path.join(path, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                txt = f.read()
        except Exception:
            continue

        docs.append(
            Document(
                doc_id=fname.replace(".txt", ""),
                title=fname,
                source="FichierLocal",
                text=txt,
            )
        )

    return docs if docs else _default_corpus()
