"""Agent routing with LangChain (brief, Week 3).

`@Ryanair News Agent <question>` in Slack -> this agent. The LLM decides which
tool(s) to use:
  - search_recent_news       -> short-term memory (ChromaDB news_memory)
  - search_brand_guidelines  -> long-term RAG (ChromaDB brand_guidelines)

Hallucination checks: the answer must cite what the tools returned, and if no
tool found anything relevant the agent refuses with a fixed message instead of
answering from the model's own knowledge.
"""
from __future__ import annotations

import os
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel

MAX_STEPS = 4
REFUSAL = (
    "I couldn't find anything about this in the recent news or in the brand guidelines, "
    "so I won't guess. Try rephrasing, or ask about a specific company or incident."
)

SYSTEM_PROMPT = """You are the market-intelligence assistant of Ryanair's PR team, inside Slack.

You have two tools:
- search_recent_news: news stories about Ryanair, easyJet and Wizz Air from the last days
  (short-term memory). Use it for questions about what happened, incidents, competitors, trends.
- search_brand_guidelines: Ryanair's internal PR guidelines (long-term knowledge).
  Use it for questions about how Ryanair should respond, policy, tone or wording.
Use one tool, both, or call a tool again with a better query.

Rules:
- Answer ONLY from the tool results. Never use your own knowledge about events or policies.
- Cite every fact: news as <url|title> (source), guidelines as `file.md#Section`.
- If the results do not answer the question, say so plainly.
- Max 150 words, Slack mrkdwn (*bold*, bullet points). Answer in the language of the question."""


class AgentAnswer(BaseModel):
    text: str
    tools_used: list[str] = []
    sources: list[str] = []
    refused: bool = False


def build_tools(memory, retrieve: Callable[[str], list], found: dict[str, list[str]]):
    """The two routes. `found` collects what each tool really returned (for citations/refusal)."""

    @tool
    def search_recent_news(query: str, days: int = 7) -> str:
        """Search recent news stories (last `days`, max 14) about Ryanair, easyJet and Wizz Air by meaning."""
        if memory is None:
            return "Recent-news memory is not available."
        hits = memory.search(query, k=6, days=max(1, min(int(days), 14)))
        hits = [h for h in hits if h.get("distance", 1) <= 0.75]
        found.setdefault("search_recent_news", []).extend(h["url"] for h in hits)
        if not hits:
            return "No matching recent stories."
        return "\n".join(
            f"- {h['title']} | company: {h['company']} | source: {h['source']} | "
            f"threat: {h['threat_level']} | sentiment: {h['sentiment']} | "
            f"published: {h.get('published') or 'unknown'} | url: {h['url']}\n  {h['text']}"
            for h in hits
        )

    @tool
    def search_brand_guidelines(query: str) -> str:
        """Search Ryanair's internal PR brand guidelines (how to respond, tone, policy)."""
        hits = retrieve(query)
        found.setdefault("search_brand_guidelines", []).extend(h.source for h in hits)
        if not hits:
            return "No matching guideline sections."
        return "\n\n".join(f"[source: {h.source}]\n{h.text}" for h in hits)

    return [search_recent_news, search_brand_guidelines]


def _default_llm():
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"), temperature=0, timeout=40)


def answer_question(question: str, llm=None, memory=None, retrieve=None) -> AgentAnswer:
    """Run the tool-calling loop and return a cited answer, or a refusal."""
    if retrieve is None:
        from backend.rag import retrieve
    if memory is None:
        from backend.memory import get_memory

        memory = get_memory()

    found: dict[str, list[str]] = {}
    tools = build_tools(memory, retrieve, found)
    by_name = {t.name: t for t in tools}
    model = (llm or _default_llm()).bind_tools(tools)

    messages: list[Any] = [SystemMessage(SYSTEM_PROMPT), HumanMessage(question)]
    reply = None
    for _ in range(MAX_STEPS):
        reply = model.invoke(messages)
        messages.append(reply)
        if not getattr(reply, "tool_calls", None):
            break
        for call in reply.tool_calls:
            chosen = by_name.get(call["name"])
            output = chosen.invoke(call["args"]) if chosen else f"Unknown tool {call['name']}"
            messages.append(ToolMessage(content=str(output), tool_call_id=call["id"]))

    sources = list(dict.fromkeys(s for hits in found.values() for s in hits))
    if not sources:  # nothing retrieved -> never answer from the model's own knowledge
        return AgentAnswer(text=REFUSAL, tools_used=list(found), refused=True)
    text = (reply.content if reply is not None and not getattr(reply, "tool_calls", None) else "").strip()
    if not text:
        return AgentAnswer(text=REFUSAL, tools_used=list(found), refused=True)
    return AgentAnswer(text=text, tools_used=list(found), sources=sources)


if __name__ == "__main__":
    import sys

    from dotenv import load_dotenv

    load_dotenv()
    result = answer_question(" ".join(sys.argv[1:]) or "What happened with Ryanair this week?")
    print(result.text, "\n\ntools:", result.tools_used, "\nsources:", result.sources)
