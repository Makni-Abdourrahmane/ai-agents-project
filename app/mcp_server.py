"""The memory store, exposed over MCP. TODO 4 and 5.

    python mcp_server.py            # serves on 8000
    PORT=8001 python mcp_server.py  # a second instance, same store

Targets MCP specification revision 2026-07-28. Every place this file relies
on that revision carries the date in a comment, because the protocol runs a
twelve month deprecation policy and a file without a date is a file nobody
can safely re-check.
"""

from __future__ import annotations

import asyncio
import os

from .memory import MemoryStore

try:
    from mcp.server import MCPServer   # revision 2026-07-28. SDK v1 had FastMCP.
except ImportError as exc:             # noqa: BLE001
    raise SystemExit(
        "Could not import MCPServer from mcp.server.\n"
        "The stable v1 line has no MCPServer class, so an unpinned install\n"
        "resolves to something that cannot run this file. Install the pin:\n"
        "    pip install --pre 'mcp==2.0.0rc1'\n"
    ) from exc


app = MCPServer("memory-desk")


# --------------------------------------------------------------------------
# TODO 4. The memory tools, over the wire.
# --------------------------------------------------------------------------
#
# These are the same three methods you wrote in block 1. What is new is that
# the description is now an interface contract for a model that is not in
# this process, which is the same lesson as week 4's tool schemas one layer
# further out.
#
# The store is loaded per call rather than held in a module global. That
# looks wasteful and it is the point: two server instances share one file, so
# each call reads the current state rather than a copy it cached at startup.
# A server that caches the store in memory is a server with session state
# hiding inside it, whatever the protocol says.

# Every tool below is served under MCP revision 2026-07-28 (stateless
# streamable HTTP). The docstrings are the descriptions a remote model reads.


@app.tool()
def remember(subject: str, kind: str, fact: str) -> str:
    """Store one fact about one resident, and return its handle.

    subject is the resident's name as used in recall. kind is a short label
    such as 'bin size' or 'address'. Returns a handle like 'fact-...'; keep it
    if the fact may need to be deleted later. Do NOT use it for anything the
    resident did not say, or for guesses.
    """
    return MemoryStore.load().write(subject, kind, fact)


@app.tool()
def recall(subject: str, query: str, k: int = 3) -> list[str]:
    """Return at most k remembered facts about ONE resident, newest first.

    Only that subject's facts are searched; another resident's facts are
    never returned. Each line starts with the date it was written. An empty
    list means nothing is remembered about this resident: ask them, and do
    not guess.
    """
    return MemoryStore.load().search_facts(subject, query,
                                           k=min(max(k, 1), 10))


@app.tool()
def forget(handle: str) -> bool:
    """Permanently delete one fact by its handle. True if it existed.

    Use it when a resident asks for something to be deleted, or a fact is
    wrong. It cannot un-say a fact already used in a conversation.
    """
    return MemoryStore.load().forget(handle)


# TODO 4. Wrap the three memory methods as MCP tools. (Done above.)
#
#   remember(subject, kind, fact) -> handle
#   recall(subject, query, k=3)   -> list of facts
#   forget(handle)                -> bool
#
# Two things that are not obvious.
#
# The docstring becomes the tool description that a model in another process
# reads, so it is prompt engineering rather than documentation. Say what the
# tool returns, when NOT to use it, and what an empty result means, exactly
# as in week 4.
#
# Load the store per call rather than holding it in a module global. That
# looks wasteful and it is the point: two instances share one file, so each
# call must read the current state. A server that caches the store at startup
# has session state hiding inside it, whatever the protocol says.


# --------------------------------------------------------------------------
# TODO 5. The handle, which is the week's central move.
# --------------------------------------------------------------------------
#
# open_case mints a name for a piece of ongoing state, and every later call
# takes that name as an ordinary argument.
#
# That is the lecture's claim made executable. The protocol carries no
# session, so the state cannot hide in the transport. It has to be somewhere
# the request can point at, and the request is written by the model, so the
# state becomes something the model can see and reason about.
#
# Compare the two shapes:
#
#   session-based   the server remembers who you are between calls
#   stateless       you say who you are, every time, in the call
#
# The second is more typing and it is the one that scales, because any
# request can land on any instance. 02_stateless.py measures that at the
# wire.

@app.tool()
def open_case(subject: str) -> str:
    """Open a case for one resident and return its handle ('case-...').

    Pass the handle back to case_subject on later calls. It is how the case
    is found again: the server remembers nothing about you between calls
    (MCP revision 2026-07-28, stateless).
    """
    return MemoryStore.load().open_case(subject)


@app.tool()
def case_subject(handle: str) -> str:
    """Return the resident a case handle belongs to.

    An empty string means the handle is unknown: it was never opened, or it
    was mistyped. Do not guess a resident from it.
    """
    return MemoryStore.load().subject_of(handle) or ""


# TODO 5. open_case(subject) -> handle, and case_subject(handle) -> subject.
# (Done above.)
#
# The handle is the state. Later calls pass it as an ordinary argument
# instead of the server remembering who you are.
#
# Write the two tools, then answer this in DECISIONS.md: what would the
# server have had to hold between calls if there were no handle, and what
# would that cost you when a second instance appears behind a load balancer?


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"MCP revision 2026-07-28, streamable HTTP, stateless")
    print(f"http://127.0.0.1:{port}/mcp")
    # stateless_http=True is the 2026-07-28 core: no initialize handshake,
    # no Mcp-Session-Id, every request self-describing. Leaving it off puts
    # the server back on the old session-based model, and 02_stateless.py
    # shows you the difference at the wire.
    asyncio.run(app.run_streamable_http_async(
        host="127.0.0.1", port=port, stateless_http=True))
