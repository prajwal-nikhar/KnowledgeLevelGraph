"""LLM provider interface.

The pipeline is offline-first and fully functional without an LLM.
Any method may return None → the pipeline falls back to heuristics.

To plug in a provider, subclass LLMProvider and pass an instance to
IngestionPipeline(llm=...). No vendor SDK is imported here.
"""
from __future__ import annotations

from abc import ABC
from typing import Any, Optional


class LLMProvider(ABC):
    def name(self) -> str:
        return self.__class__.__name__

    def extract_entities(self, chunk_text: str,
                         known_types: list[str]) -> Optional[list[dict[str, Any]]]:
        """Return [{"name","type","confidence","description"}] or None."""
        return None

    def extract_relationships(self, chunk_text: str,
                              entity_names: list[str]) -> Optional[list[dict[str, Any]]]:
        """Return [{"source","target","rel","confidence"}] or None."""
        return None

    def verify_merge(self, name_a: str, name_b: str,
                     context: str) -> Optional[bool]:
        """Return True/False to confirm/reject a borderline entity merge."""
        return None

    def classify_document(self, sample_text: str,
                          candidate_types: list[str]) -> Optional[tuple[str, float]]:
        """Return (doc_type, confidence) or None."""
        return None

    def gloss_concept(self, phrase: str, context: str) -> Optional[str]:
        """Return a one-line meaning for a proposed concept."""
        return None


class NoOpLLMProvider(LLMProvider):
    """Default: everything offline."""

    def name(self) -> str:
        return "none"
