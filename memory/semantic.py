"""Local Chroma search over revision-bound SQLite embedding caches."""

import json
import math
from typing import Protocol
from uuid import uuid4

import httpx
from sqlalchemy import text

from memory.store import MemoryStore, Record


class Embeddings(Protocol):
    def identity(self) -> str: ...
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaEmbeddings:
    def __init__(self, port: int, model: str):
        self.url = f"http://127.0.0.1:{port}"
        self.model = model

    def identity(self) -> str:
        with httpx.Client(base_url=self.url, trust_env=False, timeout=10) as client:
            tags = client.get("/api/tags").raise_for_status().json()["models"]
            item = next(m for m in tags if m["name"] == self.model)
            info = client.post("/api/show", json={"model": self.model}).raise_for_status().json()
            if (
                info.get("remote_host")
                or info.get("remote_model")
                or info.get("details", {}).get("format") != "gguf"
                or "embedding" not in info.get("capabilities", [])
                or not item.get("digest")
            ):
                raise ValueError("Local embedding model unavailable")
            return self.model + "@" + item["digest"]

    def embed(self, texts):
        with httpx.Client(base_url=self.url, trust_env=False, timeout=30) as client:
            response = client.post("/api/embed", json={"model": self.model, "input": texts})
            return response.raise_for_status().json()["embeddings"]


class ChromaSearch:
    def __init__(self, store: MemoryStore, embeddings: Embeddings):
        self.store = store
        self.embeddings = embeddings

    def scores(self, query: str, records: list[Record]) -> dict[str, float]:
        import chromadb
        from chromadb.config import Settings

        model = self.embeddings.identity()
        client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
        name = "recall-" + uuid4().hex
        collection = client.create_collection(
            name, embedding_function=None, configuration={"hnsw": {"space": "cosine"}}
        )
        try:
            for offset in range(0, len(records), 32):
                batch = records[offset : offset + 32]
                vectors = {}
                with self.store.db.session() as s:
                    for row in batch:
                        raw = s.scalar(
                            text("""SELECT vector FROM memory_vectors WHERE memory_id=:id
                            AND model=:model AND revision=:rev"""),
                            {"id": row.id, "model": model, "rev": row.revision},
                        )
                        if raw:
                            vectors[row.id] = json.loads(raw)
                missing = [r for r in batch if r.id not in vectors]
                if missing:
                    values = self.embeddings.embed([r.title + "\n" + r.body for r in missing])
                    with self.store.db.session() as s:
                        for row, vec in zip(missing, values, strict=True):
                            if not vec or not all(math.isfinite(x) for x in vec):
                                raise ValueError("Invalid embedding")
                            s.execute(
                                text("""INSERT OR REPLACE INTO memory_vectors
                                SELECT id,revision,:model,:vec FROM memories WHERE id=:id
                                AND revision=:rev"""),
                                {
                                    "id": row.id,
                                    "rev": row.revision,
                                    "model": model,
                                    "vec": json.dumps(vec),
                                },
                            )
                            vectors[row.id] = vec
                collection.add(ids=[r.id for r in batch], embeddings=[vectors[r.id] for r in batch])
            hits = collection.query(
                query_embeddings=self.embeddings.embed([query]),
                n_results=min(len(records), 8),
                include=["distances"],
            )
            return {
                key: 1 - distance
                for key, distance in zip(hits["ids"][0], hits["distances"][0], strict=True)
            }
        finally:
            client.delete_collection(name)
