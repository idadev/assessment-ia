import os

import chromadb

from app.llm import client

db = chromadb.Client()
collection = db.get_or_create_collection("docs")


def embed(text, model="text-embedding-ada-002"):
    return client.embeddings.create(model=model, input=text).data[0].embedding


def ingest(folder="docs"):
    i = 0
    for name in os.listdir(folder):
        text = open(os.path.join(folder, name), errors="ignore").read()
        for start in range(0, len(text), 4000):
            chunk = text[start:start + 4000]
            collection.add(ids=[str(i)], documents=[chunk], embeddings=[embed(chunk)])
            i += 1


if __name__ == "__main__":
    ingest()
