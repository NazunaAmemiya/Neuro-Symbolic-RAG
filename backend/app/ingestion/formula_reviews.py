"""Explicit source-bound formula transcriptions reviewed against original media."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class FormulaReview:
    source_sha256: str
    content_sha256: str
    latex: str | None
    reviewer: str
    review_kind: str


class FormulaReviewIndex:
    def __init__(self, reviews: list[FormulaReview]) -> None:
        self._reviews: dict[tuple[str, str], FormulaReview] = {}
        for review in reviews:
            key = (review.source_sha256, review.content_sha256)
            if key in self._reviews:
                raise ValueError(f"Duplicate formula review for {key}")
            self._reviews[key] = review

    def get(self, source_sha256: str, content_sha256: str) -> FormulaReview | None:
        return self._reviews.get((source_sha256, content_sha256))


def load_formula_reviews(path: Path) -> FormulaReviewIndex:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("reviews"), list):
        raise TypeError("Formula review file must contain a reviews array")
    reviews = []
    for item in payload["reviews"]:
        if not isinstance(item, dict) or item.get("status") != "reviewed_visual":
            raise ValueError("Every formula review must have status reviewed_visual")
        source_hash = item.get("source_sha256")
        content_hash = item.get("content_sha256")
        latex = item.get("latex")
        reviewer = item.get("reviewer")
        review_kind = item.get("review_kind", "transcription")
        if not isinstance(reviewer, str) or not reviewer.strip():
            raise ValueError("A formula review needs a reviewer")
        if review_kind not in {"transcription", "visual_confirmation"}:
            raise ValueError(f"Unsupported formula review kind: {review_kind}")
        if review_kind == "transcription" and (not isinstance(latex, str) or not latex.strip()):
            raise ValueError("A transcription review needs nonempty latex")
        if latex is not None and (not isinstance(latex, str) or not latex.strip()):
            raise ValueError("Formula latex must be nonempty text or null")
        if not all(
            isinstance(value, str)
            and len(value) == 64
            and all(char in "0123456789abcdef" for char in value)
            for value in (source_hash, content_hash)
        ):
            raise ValueError("Formula review hashes must be lowercase SHA-256 digests")
        reviews.append(FormulaReview(
            source_hash, content_hash, latex.strip() if latex else None,
            reviewer.strip(), review_kind,
        ))
    return FormulaReviewIndex(reviews)
