"""Bound embedding requests without changing source chunks or view offsets."""

from __future__ import annotations


def model_input(role: str, text: str) -> str:
    return f"{role}: {' '.join(text.split())}"


class EmbeddingBatchBuffer:
    def __init__(self, *, max_items: int, max_input_bytes: int, max_request_bytes: int):
        if min(max_items, max_input_bytes, max_request_bytes) < 1:
            raise ValueError("Embedding batch limits must be positive")
        if max_input_bytes > max_request_bytes:
            raise ValueError("Single-input byte limit cannot exceed request byte limit")
        self.max_items = max_items
        self.max_input_bytes = max_input_bytes
        self.max_request_bytes = max_request_bytes
        self.items: list[tuple] = []
        self.request_bytes = 0

    def add(self, item: tuple) -> list[tuple]:
        row, view, text, *_ = item
        size = len(model_input("Document", text).encode("utf-8"))
        if size > self.max_input_bytes:
            raise ValueError(
                f"Embedding view exceeds {self.max_input_bytes} UTF-8 bytes: "
                f"chunk={row['chunk_id']} view={view} bytes={size}"
            )
        ready = []
        if self.items and (len(self.items) >= self.max_items
                           or self.request_bytes + size > self.max_request_bytes):
            ready = self.drain()
        self.items.append(item)
        self.request_bytes += size
        return ready

    def drain(self) -> list[tuple]:
        ready = self.items
        self.items = []
        self.request_bytes = 0
        return ready
