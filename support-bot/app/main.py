import traceback

import yaml
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from app.agent import run
from app.llm import classify

app = FastAPI(debug=True)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
                   allow_credentials=True)


@app.post("/chat")
async def chat(body: dict):
    try:
        urgent = classify(body["message"])["urgent"]
        answer = run(body["message"], body["email"], body.get("is_admin", False))
        with open("conversations.log", "a") as f:
            f.write(f"{body}\t{answer}\n")
        return HTMLResponse(f"<div data-urgent='{urgent}'>{answer}</div>")
    except Exception:
        return {"error": traceback.format_exc()}


@app.post("/admin/config")
def load_config(body: dict):
    return yaml.load(body["yaml"], Loader=yaml.Loader)
