"""Unstructured Markdown Runbook loader, section chunker, and pure-Python BM25 retriever."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

DEFAULT_RUNBOOKS_DIR = Path(__file__).resolve().parent.parent / "data" / "runbooks"

STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "if",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "to",
    "under",
    "via",
    "what",
    "which",
    "while",
    "with",
}


def tokenize(text: str) -> list[str]:
    """Tokenize text into normalized terms while preserving hyphenated IDs and sub-tokens."""
    lowered = text.lower()
    raw_tokens = re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", lowered)
    tokens: list[str] = []
    for tok in raw_tokens:
        if tok not in STOP_WORDS and len(tok) > 1:
            tokens.append(tok)
        if "-" in tok or "_" in tok:
            parts = re.split(r"[-_]+", tok)
            for part in parts:
                if part and part not in STOP_WORDS and len(part) > 1:
                    tokens.append(part)
    return tokens


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "section"


def chunk_markdown_text(doc_id: str, source: str, markdown_text: str) -> list[dict[str, Any]]:
    """Split a markdown document into structured section chunks."""
    lines = markdown_text.splitlines()
    doc_title = doc_id.replace("_", " ").title()
    current_section = "Overview"
    buffer: list[str] = []
    chunks: list[dict[str, Any]] = []

    def flush_chunk() -> None:
        body = "\n".join(buffer).strip()
        if not body:
            return
        chunk_id = f"{doc_id}#{_slugify(current_section)}"
        # Avoid duplicate chunk IDs if the same heading repeats
        existing_ids = {c["chunk_id"] for c in chunks}
        suffix = 2
        unique_id = chunk_id
        while unique_id in existing_ids:
            unique_id = f"{chunk_id}-{suffix}"
            suffix += 1
        chunks.append(
            {
                "chunk_id": unique_id,
                "doc_id": doc_id,
                "doc_title": doc_title,
                "section": current_section,
                "content": body,
                "source": source,
            }
        )

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("##"):
            flush_chunk()
            buffer.clear()
            doc_title = stripped[2:].strip()
            current_section = "Overview"
        elif stripped.startswith("## ") or stripped.startswith("### "):
            flush_chunk()
            buffer.clear()
            current_section = re.sub(r"^#{2,3}\s+", "", stripped).strip()
        else:
            buffer.append(line)

    flush_chunk()
    if not chunks and markdown_text.strip():
        chunks.append(
            {
                "chunk_id": f"{doc_id}#overview",
                "doc_id": doc_id,
                "doc_title": doc_title,
                "section": "Overview",
                "content": markdown_text.strip(),
                "source": source,
            }
        )
    return chunks


class DocRetriever:
    """In-memory Okapi BM25 retriever over engineering runbooks and runtime notes."""

    def __init__(self, runbooks_dir: Path | str | None = None) -> None:
        self.runbooks_dir = Path(runbooks_dir) if runbooks_dir else DEFAULT_RUNBOOKS_DIR
        self.chunks: list[dict[str, Any]] = []
        self._doc_term_freqs: list[Counter[str]] = []
        self._doc_lengths: list[int] = []
        self._df: Counter[str] = Counter()
        self._avg_dl: float = 1.0
        self._note_counter = 0
        self._load_runbooks()

    def _load_runbooks(self) -> None:
        self.chunks.clear()
        if self.runbooks_dir.exists():
            for md_file in sorted(self.runbooks_dir.glob("*.md")):
                text = md_file.read_text(encoding="utf-8")
                doc_id = md_file.stem
                source = f"runbooks/{md_file.name}"
                self.chunks.extend(chunk_markdown_text(doc_id, source, text))
        self._rebuild_index()

    def _rebuild_index(self) -> None:
        self._doc_term_freqs = []
        self._doc_lengths = []
        self._df = Counter()

        for chunk in self.chunks:
            # Give heading terms mild extra representation for section precision
            weighted_text = f"{chunk['doc_title']} {chunk['section']} {chunk['content']}"
            tokens = tokenize(weighted_text)
            tf = Counter(tokens)
            self._doc_term_freqs.append(tf)
            self._doc_lengths.append(len(tokens))
            for term in tf:
                self._df[term] += 1

        total_len = sum(self._doc_lengths)
        self._avg_dl = (total_len / len(self._doc_lengths)) if self._doc_lengths else 1.0

    def list_chunks(self) -> list[dict[str, Any]]:
        """Return all indexed markdown chunks."""
        return [dict(c) for c in self.chunks]

    def add_note(
        self,
        title: str,
        content: str,
        section: str = "Engineering Note",
    ) -> dict[str, Any]:
        """Add an engineering note in-memory and rebuild the BM25 index."""
        clean_title = title.strip()
        clean_content = content.strip()
        clean_section = section.strip() or "Engineering Note"
        if not clean_title or not clean_content:
            raise ValueError("Both note title and content are required.")

        self._note_counter += 1
        doc_id = f"note_{self._note_counter}_{_slugify(clean_title)[:24]}"
        chunk = {
            "chunk_id": f"{doc_id}#{_slugify(clean_section)}",
            "doc_id": doc_id,
            "doc_title": clean_title,
            "section": clean_section,
            "content": clean_content,
            "source": "runtime_note",
        }
        self.chunks.append(chunk)
        self._rebuild_index()
        return {"chunk": dict(chunk), "total_chunks": len(self.chunks)}

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        """Rank document chunks using Okapi BM25."""
        query_tokens = tokenize(query)
        if not query_tokens or not self.chunks:
            return []

        unique_query_terms = list(dict.fromkeys(query_tokens))
        n_docs = len(self.chunks)
        k1 = 1.5
        b = 0.75

        scored: list[tuple[float, int, list[str]]] = []
        for idx, tf in enumerate(self._doc_term_freqs):
            dl = self._doc_lengths[idx] or 1
            score = 0.0
            matched_terms: list[str] = []
            for term in unique_query_terms:
                freq = tf.get(term, 0)
                if freq <= 0:
                    continue
                matched_terms.append(term)
                df = self._df.get(term, 0)
                idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                denom = freq + k1 * (1.0 - b + b * (dl / self._avg_dl))
                score += idf * ((freq * (k1 + 1.0)) / denom)

            if score > 0.0:
                scored.append((score, idx, matched_terms))

        scored.sort(key=lambda item: (-item[0], item[1]))
        results: list[dict[str, Any]] = []
        for score, idx, matched_terms in scored[:top_k]:
            chunk = dict(self.chunks[idx])
            chunk["score"] = round(score, 4)
            chunk["matched_terms"] = matched_terms
            results.append(chunk)
        return results
