"""
Retrieval over the music knowledge base in data/knowledge/.

Each markdown file is split into sections ("## lofi"). A section starts with
"key: value" fields (aliases, related, profile, ...) followed by prose. Two
kinds of lookup are offered:

- search():         BM25 keyword ranking, used to give the LLM relevant notes.
- find_mentions():  sections whose name or alias appears in the request,
                    used by the offline planner.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "data" / "knowledge"

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "for", "from",
    "i", "im", "in", "into", "is", "it", "its", "me", "my", "of", "on", "or",
    "please", "so", "some", "something", "that", "the", "this", "to", "want",
    "with", "you", "your", "music", "song", "songs", "track", "tracks", "play",
    "give", "need", "like", "get", "while", "would", "really", "very", "just",
}
TITLE_BOOST = 3  # a section's name and aliases count this many times in BM25


def tokenize(text: str) -> List[str]:
    """Lowercase words with a light plural strip ("beats" -> "beat")."""
    words = re.findall(r"[a-z0-9&]+", text.lower())
    return [w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w
            for w in words]


@dataclass
class Passage:
    """One section of a knowledge document."""
    source: str                     # file stem, e.g. "genres"
    title: str                      # section heading, e.g. "lofi"
    fields: Dict[str, str]          # "key: value" lines at the top of the section
    body: str                       # prose after the fields
    tokens: List[str] = field(default_factory=list, repr=False)

    @property
    def id(self) -> str:
        return f"{self.source}:{self.title}"

    @property
    def aliases(self) -> List[str]:
        extra = [a.strip() for a in self.fields.get("aliases", "").split(",") if a.strip()]
        return [self.title, *extra]

    @property
    def text(self) -> str:
        """The section as the LLM sees it."""
        lines = [f"[{self.id}]"]
        lines += [f"{key}: {value}" for key, value in self.fields.items() if key != "aliases"]
        lines.append(self.body)
        return "\n".join(lines)

    def profile(self) -> Dict:
        """Parses "profile: genre=lofi; energy=0.40; ..." into a dict with typed values."""
        result = {}
        for pair in self.fields.get("profile", "").split(";"):
            if "=" not in pair:
                continue
            key, value = (part.strip() for part in pair.split("=", 1))
            if value in ("true", "false"):
                result[key] = value == "true"
            else:
                try:
                    result[key] = float(value)
                except ValueError:
                    result[key] = value
        return result


def parse_document(path: Path) -> List[Passage]:
    """Splits one markdown file into passages at each "## " heading."""
    passages = []
    for chunk in re.split(r"^## ", path.read_text(), flags=re.M)[1:]:
        heading, _, rest = chunk.partition("\n")
        fields, body_lines, in_fields = {}, [], True
        for line in rest.strip().splitlines():
            match = re.match(r"^([a-z_]+):\s*(.+)$", line) if in_fields else None
            if match:
                fields[match.group(1)] = match.group(2).strip()
            else:
                in_fields = False
                body_lines.append(line)
        passages.append(Passage(path.stem, heading.strip(), fields, "\n".join(body_lines).strip()))
    return passages


class KnowledgeBase:
    """An in-memory index over all knowledge passages."""

    def __init__(self, passages: List[Passage]):
        self.passages = passages
        for p in passages:
            p.tokens = tokenize(" ".join(p.aliases)) * TITLE_BOOST + tokenize(p.body)
        self._doc_freq = Counter(t for p in passages for t in set(p.tokens))
        self._avg_len = sum(len(p.tokens) for p in passages) / max(len(passages), 1)

    @classmethod
    def from_dir(cls, path: Path = KNOWLEDGE_DIR) -> "KnowledgeBase":
        passages = [p for f in sorted(path.glob("*.md")) for p in parse_document(f)]
        if not passages:
            raise FileNotFoundError(f"no knowledge sections found in {path}")
        return cls(passages)

    def get(self, passage_id: str) -> Optional[Passage]:
        return next((p for p in self.passages if p.id == passage_id), None)

    def titles(self, source: str) -> List[str]:
        return [p.title for p in self.passages if p.source == source]

    def search(self, query: str, k: int = 5, source: Optional[str] = None,
               k1: float = 1.5, b: float = 0.75) -> List[Tuple[Passage, float]]:
        """Ranks passages by BM25 relevance to the query; returns the top k with scores > 0."""
        # Single letters ("s" from "grandma's") would match every note with a possessive
        terms = [t for t in tokenize(query) if t not in STOPWORDS and len(t) > 1]
        n = len(self.passages)
        scored = []
        for p in self.passages:
            if source and p.source != source:
                continue
            counts = Counter(p.tokens)
            score = 0.0
            for term in set(terms):
                tf = counts.get(term, 0)
                if not tf:
                    continue
                idf = math.log(1 + (n - self._doc_freq[term] + 0.5) / (self._doc_freq[term] + 0.5))
                score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(p.tokens) / self._avg_len))
            if score > 0:
                scored.append((p, round(score, 3)))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:k]

    def find_mentions(self, query: str, source: str) -> List[Tuple[Passage, str]]:
        """Passages from `source` whose name or an alias appears in the query as whole words.

        Sorted most specific first (longest alias), so "working out" beats "working".
        """
        words = tokenize(query)
        found = []
        for p in self.passages:
            if p.source != source:
                continue
            best = None
            for alias in p.aliases:
                alias_words = tokenize(alias)
                if alias_words and _contains(words, alias_words):
                    if best is None or len(alias_words) > len(tokenize(best)):
                        best = alias
            if best:
                found.append((p, best))
        found.sort(key=lambda item: len(tokenize(item[1])), reverse=True)
        return found


def _contains(words: List[str], phrase: List[str]) -> bool:
    """True if `phrase` appears in `words` as a contiguous run, or joined ("lo fi" ~ "lofi")."""
    n = len(phrase)
    joined = "".join(phrase)
    for i in range(len(words)):
        if words[i:i + n] == phrase:
            return True
        # "lofi" in the request should match the alias "lo-fi" and vice versa
        for j in range(i + 1, min(i + 4, len(words)) + 1):
            if "".join(words[i:j]) == joined:
                return True
    return False
