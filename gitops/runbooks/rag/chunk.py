"""Splits a document into the pieces that are searched. One idea per piece, small enough for the embedding model."""
import re
from dataclasses import dataclass

MAX_WORDS = 150  # the embedding model reads 256 tokens and silently ignores the rest


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    kind: str       # runbook or incident
    scope: str      # a namespace, or shared
    updated: str
    source: str
    body: str


def parse(name: str, text: str) -> Document:
    match = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not match:
        raise ValueError(f"{name}: no front matter")
    meta = dict(line.split(": ", 1) for line in match[1].splitlines())
    if missing := {"title", "kind", "scope", "updated"} - set(meta):
        raise ValueError(f"{name}: missing {', '.join(sorted(missing))}")
    if meta["kind"] not in ("runbook", "incident"):
        raise ValueError(f"{name}: unknown kind {meta['kind']}")
    return Document(name, meta["title"], meta["kind"], meta["scope"], meta["updated"], meta.get("source", ""), match[2].strip())


def windows(text: str, size: int = MAX_WORDS, overlap: int = 30) -> list[str]:
    words = re.findall(r"\S+\s*", text)
    if len(words) <= size:
        return [text.strip()]
    return ["".join(words[i:i + size]).strip() for i in range(0, len(words) - overlap, size - overlap)]


def by_heading(doc: Document) -> list[str]:
    """One piece per section, with the title in front: a section called "Fix" does not say what it fixes."""
    sections = [s.strip() for s in re.split(r"^(?=## )", doc.body, flags=re.M) if s.strip()]
    return [f"{doc.title}\n{piece}" for section in sections for piece in windows(section)]


def by_heading_plain(doc: Document) -> list[str]:
    """Without the title. Only for the comparison in eval/."""
    return [piece.removeprefix(f"{doc.title}\n") for piece in by_heading(doc)]


def by_size(doc: Document) -> list[str]:
    """Fixed windows that ignore the structure. Only for the comparison in eval/."""
    return windows(doc.body, 60, 15)
