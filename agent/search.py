"""Keyword search over the runbooks: BM25, standard library only.

BM25 scores a document by how many of the query's words it contains, weighting rare words more
and long documents less. With about ten short runbooks that is enough, and it is deterministic:
the same query always ranks the same way, which is what lets the agent's tests be exact.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

RUNBOOKS = Path(__file__).parent / "runbooks"
STOPWORDS = frozenset(
    "a an and are as at be but by for if in is it of on or so that the then to was with".split()
)
K1, B = (
    1.5,
    0.75,
)  # the usual BM25 constants: how fast repeats stop counting, how much length matters
TITLE_WEIGHT = 3  # a word in the title or the alert names counts three times


def tokens(text: str) -> list[str]:
    """Lower-case words, camelCase split (ServerGivenUp is server given up), crude stemming."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    words = [w for w in re.findall(r"[a-z0-9]+", spaced.lower()) if w not in STOPWORDS]
    return [stem(w) for w in words]


def stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


@dataclass(frozen=True)
class Runbook:
    name: str  # the file name without .md
    title: str
    alerts: tuple[str, ...]
    body: str


@dataclass(frozen=True)
class Hit:
    runbook: Runbook
    score: float


def load(directory: Path = RUNBOOKS) -> list[Runbook]:
    books = []
    for path in sorted(directory.glob("*.md")):
        _, header, body = path.read_text().split("---\n", 2)
        meta = yaml.safe_load(header)
        books.append(Runbook(path.stem, meta["title"], tuple(meta["alerts"]), body.strip()))
    return books


class Index:
    def __init__(self, books: list[Runbook]) -> None:
        self.books = books
        self.counts = [
            Counter(tokens(b.body) + TITLE_WEIGHT * tokens(f"{b.title} {' '.join(b.alerts)}"))
            for b in books
        ]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.average = sum(self.lengths) / len(books)
        self.containing = Counter(word for c in self.counts for word in c)

    def search(self, query: str, limit: int = 3) -> list[Hit]:
        wanted = set(tokens(query))
        n = len(self.books)
        hits = []
        for book, counts, length in zip(self.books, self.counts, self.lengths, strict=True):
            score = 0.0
            for word in wanted & counts.keys():
                idf = math.log(
                    1 + (n - self.containing[word] + 0.5) / (self.containing[word] + 0.5)
                )
                tf = counts[word]
                score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / self.average))
            if score > 0:
                hits.append(Hit(book, round(score, 3)))
        return sorted(hits, key=lambda h: (-h.score, h.runbook.name))[:limit]


def search(query: str, limit: int = 3) -> list[Hit]:
    return Index(load()).search(query, limit)
