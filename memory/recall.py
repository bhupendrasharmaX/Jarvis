import json
import logging
import re
import time

from memory.semantic import ChromaSearch, OllamaEmbeddings
from memory.store import MemoryStore, Record, normalized, project_key
from security.private_text import sensitive

STOP = set(
    (
        "a an the my me project continue resume what is are do did does to of for in on i we "
        "it and can you please tell about how with"
    ).split()
)


def tokens(value):
    return {w for w in re.findall(r"\w+", normalized(value)) if len(w) > 1 and w not in STOP}


class Recall:
    def __init__(self, store: MemoryStore, settings):
        self.store = store
        self.semantic = (
            ChromaSearch(store, OllamaEmbeddings(settings.ollama_port, settings.embedding_model))
            if settings.semantic_memory and settings.local_enabled
            else None
        )
        self.status = ""

    def search(
        self, query: str, project: str = "", limit: int = 5, *, include_preferences: bool = True
    ) -> list[tuple[Record, float]]:
        self.status = ""
        scope = project_key(project)
        if not query.strip() or sensitive(query):
            return []
        rows = self.store.records(scope, include_preferences=include_preferences)
        words = tokens(query) - tokens(scope)
        resume = bool(
            scope and re.search(r"\b(?:continue|resume)\b", normalized(query)) and not words
        )
        semantic = {}
        if self.semantic and rows and words:
            try:
                semantic = self.semantic.scores(query, rows)
            except Exception as error:
                self.status = "Semantic search unavailable; using word matches."
                logging.getLogger(__name__).warning(
                    "memory.semantic.unavailable.%s", type(error).__name__
                )
        scores = []
        for row in rows:
            title_matches = words & tokens(row.title) if words else set()
            missing = words - title_matches
            body_matches = missing & tokens(row.body) if missing else set()
            score = (len(title_matches) + len(body_matches)) / max(len(words), 1)
            if title_matches:
                score += 0.15
            similarity = semantic.get(row.id, 0)
            if similarity >= 0.78:
                score = max(score, similarity)
            if resume and row.project == scope and row.kind in {"project", "summary"}:
                score = max(score, 0.72)
            if score >= 0.34:
                age = max(0, time.time() - row.updated) / 86400
                scores.append((row, round(score + 0.04 / (1 + age / 30), 4)))
        scores.sort(key=lambda hit: (-hit[1], -hit[0].updated, hit[0].id))
        # Validate revision and expiry again after a potentially slow embedding call.
        current = self.store.revisions(scope, include_preferences=include_preferences)
        return [(r, s) for r, s in scores if current.get(r.id) == r.revision][:limit]

    def context(self, query: str, project: str) -> str:
        requested = self.resume_target(query)
        if requested and requested != project_key(project):
            return ""
        hits = self.search(query, project, 3)
        if not hits:
            return ""
        words = tokens(query)

        def excerpt(record: Record) -> str:
            if len(record.body) <= 700:
                return record.body
            windows = (record.body[i : i + 700] for i in range(0, len(record.body), 500))
            return max(windows, key=lambda passage: len(words & tokens(passage)))

        return json.dumps(
            [{"id": r.id, "title": r.title, "excerpt": excerpt(r)} for r, _ in hits],
            ensure_ascii=False,
        )

    @staticmethod
    def resume_target(query: str) -> str:
        match = re.fullmatch(
            r"(?:continue|resume) (?:my |the )?([\w][\w .-]{0,79}?) project[.!?]?",
            normalized(query),
        )
        return match[1] if match else ""

    def named_resume(self, query: str) -> str:
        requested = self.resume_target(query)
        return requested if requested and requested in self.store.projects() else ""
