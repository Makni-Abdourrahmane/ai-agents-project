"""The memory store, and the handle. TODO 1 to 3.

Two things live here and they are easy to confuse.

**Memory** is what the agent remembers about a resident across runs: facts,
written once and searched later. It is a store.

**A handle** is a name for a piece of state that the agent carries in its own
messages. It is not memory, it is an address. `open_case` mints one, and
every later call passes it back as an ordinary argument.

The distinction is the whole week. Block 2 shows why: when the protocol stops
carrying state for you, the state does not vanish, it becomes an argument
with a name the model can see.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from project.trace import repo_root

# Anchored at the repository root, so the store is the same file whichever
# folder a script is started from.
DEFAULT_PATH = repo_root() / "artifacts" / "memory_store.json"

# Retention: a fact older than this is deleted the next time the store is
# written to or searched. 180 days covers an ongoing case with room to spare;
# "forever" is not a defensible answer for residents' data.
RETENTION_DAYS = 180


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


@dataclass
class Fact:
    subject: str
    kind: str
    text: str
    handle: str
    written_at: str


@dataclass
class MemoryStore:
    """A file-backed store. Deliberately not a database and not a vector store.

    Week 7 replaces `search` with real retrieval over embeddings. Keep the
    keyword version behind this one method and next week costs you ten lines
    instead of a refactor.
    """

    path: Path = DEFAULT_PATH
    facts: list[Fact] = field(default_factory=list)
    cases: dict[str, str] = field(default_factory=dict)

    # ----------------------------------------------------------------
    # TODO 1. Writing, and the handle it returns.
    # ----------------------------------------------------------------

    def write(self, subject: str, kind: str, text: str) -> str:
        """TODO 1. Append one fact and return a handle for it.

        Three decisions here, and all three go in DECISIONS.md with a reason.

        What does a handle look like? A sequential `fact-0007` tells anyone
        who sees it how many facts exist and lets them guess `fact-0006`,
        which is a read of somebody else's data. Week 12 attacks exactly
        this.

        What happens when a new fact contradicts an older one? Keeping both
        means `recall` can return two contradictory facts and something has
        to cope. Overwriting means losing what changed and when. Pick one.

        How long does a record live? Nothing here expires, which is a choice
        and the wrong one for a real service holding residents' data. If you
        keep it, say so rather than leaving it unsaid.
        """
        self._purge_expired()
        # Handle: random, not sequential. 'fact-' plus 12 random URL-safe
        # characters (72 bits). It reveals nothing about how many facts exist
        # and the next one cannot be guessed from this one.
        handle = f"fact-{secrets.token_urlsafe(9)}"
        # Conflict policy: keep both. A newer fact does not overwrite an
        # older one of the same kind; every fact carries its date and search
        # returns the newest first, so the change and its date stay visible.
        self.facts.append(Fact(subject=subject, kind=kind, text=text,
                               handle=handle,
                               written_at=_now().isoformat(timespec="seconds")))
        self.save()
        return handle

    # ----------------------------------------------------------------
    # TODO 2. Searching, and what k costs.
    # ----------------------------------------------------------------

    def search(self, subject: str, query: str, k: int = 3) -> list[str]:
        """What the application knows for this request: the resident's own
        facts first (week 6), then the k best handbook passages (week 7,
        dense retrieval, 600/80 chunks, as DECISIONS.md week 7 chose).

        If retrieval is unavailable (the embedding model is not running),
        the resident's facts are still returned and nothing is invented.
        """
        facts = self.search_facts(subject, query, k=k)
        try:
            from .chunking import load_chunks
            from .retrieval import DenseIndex
            if not hasattr(MemoryStore, "_index"):
                MemoryStore._index = DenseIndex(load_chunks(600, 80),
                                                name="app_s600_o80")
            passages = [c.text for c in MemoryStore._index.search(query, k=k)]
        except Exception:                                   # noqa: BLE001
            if not facts:
                raise          # nothing at all: let the retry policy see it
            passages = []
        return facts + passages

    def search_facts(self, subject: str, query: str, k: int = 3) -> list[str]:
        """TODO 2. Return at most k remembered facts about ONE subject.

        Scope to the subject BEFORE you score anything. That is not an
        optimization, it is the boundary that stops one resident's memory
        leaking into another's conversation, and it belongs here rather than
        in a sentence asking the model not to do it.

        Keyword overlap is fine. Week 7 replaces the body of this method
        with embeddings and the signature does not change, so keep the
        matching inside this one method.

        Then answer, at the checkpoint: what does k cost you in tokens per
        call, and what happens when the store holds four hundred facts?
        """
        self._purge_expired()
        # The boundary: only this subject's facts are ever scored.
        mine = [f for f in self.facts if f.subject == subject]
        q = _words(query)
        # Insertion order (i) breaks ties between facts written in the same
        # second, so "newest first" holds even then.
        scored = [(len(q & _words(f.text + " " + f.kind)), f.written_at, i, f)
                  for i, f in enumerate(mine)]
        # Best keyword overlap first, newest first on a tie. A fact with no
        # overlap is still returned when there is room, because a resident's
        # own facts are usually relevant to their own question.
        scored.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
        return [f"[{f.written_at[:10]}] {f.kind}: {f.text}"
                for _, _, _, f in scored[:max(0, k)]]

    # ----------------------------------------------------------------
    # TODO 3. Forgetting, which is not optional.
    # ----------------------------------------------------------------

    def forget(self, handle: str) -> bool:
        """TODO 3. Hard delete by handle. Return whether it existed.

        Not optional. A store that can only be written to is not a store you
        can operate, and "we keep everything forever" is an answer with a
        legal department attached to it.

        One line in DECISIONS.md about what this does NOT reach: anything
        already copied into a running conversation's messages. Deleting the
        fact does not un-say it.
        """
        before = len(self.facts)
        self.facts = [f for f in self.facts if f.handle != handle]
        existed = len(self.facts) < before
        if existed:
            self.save()
        return existed

    def _purge_expired(self) -> None:
        """Delete every fact older than RETENTION_DAYS."""
        cutoff = _now() - timedelta(days=RETENTION_DAYS)
        kept = [f for f in self.facts
                if datetime.fromisoformat(f.written_at) >= cutoff]
        if len(kept) != len(self.facts):
            self.facts = kept
            self.save()

    # ----------------------------------------------------------------
    # The handle, which is block 2's subject
    # ----------------------------------------------------------------

    def open_case(self, subject: str) -> str:
        """Mint an explicit handle for a piece of ongoing state."""
        handle = f"case-{secrets.token_hex(6)}"
        self.cases[handle] = subject
        self.save()
        return handle

    def subject_of(self, handle: str) -> str | None:
        return self.cases.get(handle)

    # ----------------------------------------------------------------
    # Persistence
    # ----------------------------------------------------------------

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "facts": [vars(f) for f in self.facts],
            "cases": self.cases,
        }, indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = DEFAULT_PATH) -> "MemoryStore":
        store = cls(path=path)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            store.facts = [Fact(**f) for f in data.get("facts", [])]
            store.cases = data.get("cases", {})
        return store
