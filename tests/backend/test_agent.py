from langchain_core.messages import AIMessage

from backend import agent
from backend.rag import Hit


class ScriptedLLM:
    """Fake chat model: returns the given AI messages in order and records what it saw."""

    def __init__(self, *replies):
        self.replies, self.seen, self.tools = list(replies), [], None

    def bind_tools(self, tools):
        self.tools = [t.name for t in tools]
        return self

    def invoke(self, messages):
        self.seen.append(list(messages))
        return self.replies.pop(0)


class FakeMemory:
    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def search(self, query, k=6, days=7):
        self.queries.append((query, days))
        return self.hits


NEWS = [{"title": "Ryanair cancels 400 flights", "company": "Ryanair", "source": "BBC", "threat_level": "high",
         "sentiment": "negative", "published": "", "url": "https://bbc.example/1", "text": "ATC strike", "distance": 0.2}]
GUIDE = [Hit(source="disruptions_and_strikes.md#Air traffic control strikes", text="Apologise...", distance=0.3)]


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"id-{name}"}])


def test_news_question_routes_to_memory_and_cites():
    llm = ScriptedLLM(call("search_recent_news", query="strike", days=30),
                      AIMessage(content="Ryanair cancelled 400 flights (<https://bbc.example/1|BBC>)."))
    memory = FakeMemory(NEWS)
    answer = agent.answer_question("What happened with strikes?", llm, memory, retrieve=lambda q: [])
    assert llm.tools == ["search_recent_news", "search_brand_guidelines"]
    assert answer.tools_used == ["search_recent_news"] and not answer.refused
    assert answer.sources == ["https://bbc.example/1"]
    assert memory.queries == [("strike", 14)]  # days capped to the 14-day memory
    tool_result = llm.seen[1][-1].content
    assert "Ryanair cancels 400 flights" in tool_result and "BBC" in tool_result


def test_policy_question_can_use_both_tools():
    llm = ScriptedLLM(
        AIMessage(content="", tool_calls=[
            {"name": "search_recent_news", "args": {"query": "strike"}, "id": "a"},
            {"name": "search_brand_guidelines", "args": {"query": "strike response"}, "id": "b"}]),
        AIMessage(content="Apologise and blame ATC (`disruptions_and_strikes.md#Air traffic control strikes`)."))
    answer = agent.answer_question("How do we respond to the strike?", llm, FakeMemory(NEWS), lambda q: GUIDE)
    assert set(answer.tools_used) == {"search_recent_news", "search_brand_guidelines"}
    assert "disruptions_and_strikes.md#Air traffic control strikes" in answer.sources


def test_refuses_when_tools_find_nothing():
    llm = ScriptedLLM(call("search_recent_news", query="football"),
                      AIMessage(content="Ryanair sponsors Real Madrid."))  # invented - must not reach Slack
    answer = agent.answer_question("Football sponsorship?", llm, FakeMemory([]), lambda q: [])
    assert answer.refused and answer.text == agent.REFUSAL


def test_refuses_when_model_skips_tools():
    llm = ScriptedLLM(AIMessage(content="I think everything is fine."))
    answer = agent.answer_question("Anything new?", llm, FakeMemory(NEWS), lambda q: GUIDE)
    assert answer.refused


def test_far_away_memory_hits_are_ignored():
    far = [{**NEWS[0], "distance": 0.9}]
    llm = ScriptedLLM(call("search_recent_news", query="weather"), AIMessage(content="..."))
    assert agent.answer_question("weather?", llm, FakeMemory(far), lambda q: []).refused
