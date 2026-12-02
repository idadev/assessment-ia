from app.ingest import collection, embed, ingest


def search(question):
    ingest()
    vector = embed(question, model="text-embedding-3-small")
    result = collection.query(query_embeddings=[vector], n_results=20)
    return "\n".join(result["documents"][0])
