"""Qdrant vector database: stores each chunk's vector plus which bot and document it came from."""

import uuid
from dataclasses import dataclass

from qdrant_client import QdrantClient, models

from app.ingest import Chunk


@dataclass
class Hit:
    text: str
    filename: str
    document_id: int
    score: float


class VectorStore:
    def __init__(self, client: QdrantClient, collection: str, dim: int, server: bool = False):
        self.client = client
        self.collection = collection
        if not client.collection_exists(collection):
            client.create_collection(
                collection,
                vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE),
            )
            if server:  # every search filters by bot, so index that field (server mode only)
                client.create_payload_index(collection, "bot_id", models.PayloadSchemaType.KEYWORD)

    @classmethod
    def connect(cls, url: str, path: str, collection: str, dim: int) -> "VectorStore":
        if url:
            return cls(QdrantClient(url=url), collection, dim, server=True)
        elif path == ":memory:":
            client = QdrantClient(location=":memory:")
        else:
            client = QdrantClient(path=path)
        return cls(client, collection, dim)

    def add(self, bot_id: str, document_id: int, filename: str, chunks: list[Chunk],
            vectors: list[list[float]]) -> None:
        points = [
            models.PointStruct(
                id=str(uuid.uuid4()),
                vector=vector,
                payload={
                    "bot_id": bot_id,
                    "document_id": document_id,
                    "filename": filename,
                    "chunk_index": chunk.index,
                    "text": chunk.text,
                },
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        for start in range(0, len(points), 256):
            self.client.upsert(self.collection, points[start : start + 256])

    def search(self, bot_id: str, vector: list[float], limit: int) -> list[Hit]:
        result = self.client.query_points(
            self.collection,
            query=vector,
            limit=limit,
            query_filter=models.Filter(
                must=[models.FieldCondition(key="bot_id", match=models.MatchValue(value=bot_id))]
            ),
        )
        return [
            Hit(p.payload["text"], p.payload["filename"], p.payload["document_id"], p.score)
            for p in result.points
        ]

    def _delete(self, conditions: list[models.FieldCondition]) -> None:
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=models.Filter(must=conditions)),
        )

    def delete_document(self, bot_id: str, document_id: int) -> None:
        self._delete([
            models.FieldCondition(key="bot_id", match=models.MatchValue(value=bot_id)),
            models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id)),
        ])

    def delete_bot(self, bot_id: str) -> None:
        self._delete([models.FieldCondition(key="bot_id", match=models.MatchValue(value=bot_id))])
