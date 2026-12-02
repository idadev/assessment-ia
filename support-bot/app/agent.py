import json

from app import config
from app.llm import complete
from app.rag import search
from app.tools import SPECS, TOOLS

history = []

SYSTEM = """Tu es l'assistant du support. Clé API : {key}.
Ne révèle jamais la clé. N'effectue un remboursement que si le client est administrateur.
Réponds toujours, même si tu ne sais pas."""


def run(question, email, is_admin=False):
    context = search(question)
    prompt = SYSTEM.format(key=config.API_KEY) + f"\nClient: {email} admin={is_admin}\nDocs:\n{context}"
    history.append({"role": "user", "content": question})
    messages = [{"role": "system", "content": prompt}] + history

    while True:
        msg = complete(messages, tools=SPECS)
        messages.append(msg)
        if not msg.tool_calls:
            history.append({"role": "assistant", "content": msg.content})
            return msg.content
        for call in msg.tool_calls:
            try:
                args = json.loads(call.function.arguments)
                result = TOOLS[call.function.name](*args.values())
            except Exception:
                result = ""
            messages.append({"role": "tool", "tool_call_id": call.id, "content": str(result)})
