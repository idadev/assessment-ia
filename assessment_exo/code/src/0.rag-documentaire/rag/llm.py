from __future__ import annotations

import re


class MistralClient:
    """
    Client LLM style Mistral (stub exécutable).
    En production: appel à un endpoint souverain (on-prem / cloud qualifié).
    Ici: génération simple basée sur le contexte (pour exécution sans dépendances).
    """

    def __init__(self, model_name: str = "mistral-large") -> None:
        self.model_name = model_name

    def generate(self, prompt: str, max_tokens: int = 400, temperature: float = 0.2) -> str:
        # Génération : extrait quelques phrases du contexte et les reformule.
        # Hypothèse: si le contexte est bon, l'LLM répondra correctement.
        ctx = self._extract_context(prompt)
        question = self._extract_question(prompt)
        answer = self._compose_answer(ctx, question)
        return answer[: max_tokens * 4]  # approx chars

    @staticmethod
    def _extract_context(prompt: str) -> str:
        m = re.search(r"### CONTEXTE\s*(.*?)### QUESTION", prompt, flags=re.S | re.I)
        return m.group(1).strip() if m else ""

    @staticmethod
    def _extract_question(prompt: str) -> str:
        m = re.search(r"### QUESTION\s*(.*?)### RÉPONSE", prompt, flags=re.S | re.I)
        return m.group(1).strip() if m else ""

    @staticmethod
    def _compose_answer(context: str, question: str) -> str:
        # Réponse "administrative" générique.
        # On cite des passages en les mettant entre guillemets.
        sents = re.split(r"(?<=[\.\!\?])\s+", context)
        cited = [s.strip() for s in sents if len(s.strip()) > 40][:3]
        citations = "\n".join([f'- "{c}"' for c in cited]) if cited else "- (Aucune citation disponible)"
        return (
            "Réponse (prototype):\n"
            f"Vous demandez: {question}\n\n"
            "Sur la base du contexte fourni, on peut retenir les éléments suivants:\n"
            f"{citations}\n\n"
            "Conclusion: la réponse doit être formulée en restant conforme aux textes applicables et "
            "à la terminologie officielle. En cas d'incertitude, expliciter les limites et proposer "
            "une validation par l'équipe compétente.\n"
        )
