"""Keeping /agent conversations between questions and across restarts (no Azure account needed)."""
import pytest
from azure.core.exceptions import ResourceNotFoundError
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import database.db as db
from agent.conversations import BlobConversations, MemoryConversations, conversation_store
from agent.graph import GRAPH_NOTE, MAX_TURNS, build_graph
from api.main import app, get_agent, get_conversations
from tests.test_agent_graph import FakeLLM, call
from tests.test_stat_query import build_test_league


class FakeDownload:
    def __init__(self, data):
        self.data = data

    def readall(self):
        return self.data


class FakeBlob:
    def __init__(self, files, name):
        self.files, self.name = files, name

    def download_blob(self):
        if self.name not in self.files:
            raise ResourceNotFoundError("no such blob")
        return FakeDownload(self.files[self.name])

    def upload_blob(self, data, overwrite=False, **kwargs):
        assert overwrite
        self.files[self.name] = data.encode()


class FakeContainer:
    """Stands in for azure.storage.blob.ContainerClient: the files live in a dict."""

    def __init__(self):
        self.files = {}

    def get_blob_client(self, name):
        return FakeBlob(self.files, name)


class BrokenStore:
    def load(self, conversation_id):
        raise OSError("storage unreachable")

    def save(self, conversation_id, messages):
        raise OSError("storage unreachable")


A_CONVERSATION = [
    HumanMessage("Sam Shooter 3P%?"),
    AIMessage("", tool_calls=[call("query_stats", {"player": "Sam Shooter", "stats": ["fg3_pct"]}, "c1")]),
    ToolMessage("9/20 = 45.0%", tool_call_id="c1"),
    HumanMessage("Check the numbers.", name=GRAPH_NOTE),
    AIMessage("45.0%."),
]


@pytest.mark.parametrize("store", [MemoryConversations(), BlobConversations("unused", client=FakeContainer())])
def test_messages_come_back_as_saved(store):
    assert store.load("new-one") == []
    store.save("abc_123", A_CONVERSATION)
    loaded = store.load("abc_123")
    assert [type(m) for m in loaded] == [type(m) for m in A_CONVERSATION]
    assert loaded[1].tool_calls[0]["args"]["player"] == "Sam Shooter"
    assert loaded[2].tool_call_id == "c1" and loaded[3].name == GRAPH_NOTE


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", "x" * 65, "a.json"])
def test_ids_that_are_not_plain_names_are_refused(bad):
    store = BlobConversations("unused", client=FakeContainer())
    with pytest.raises(ValueError):
        store.save(bad, A_CONVERSATION)
    with pytest.raises(ValueError):
        store.load(bad)


def test_the_setting_chooses_the_store(monkeypatch):
    monkeypatch.delenv("SPORTS_CONVERSATIONS_URL", raising=False)
    assert isinstance(conversation_store(), MemoryConversations)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    original = db.DATABASE_FILE
    db.DATABASE_FILE = str(tmp_path_factory.mktemp("conversations") / "league.db")
    build_test_league()
    yield TestClient(app)
    app.dependency_overrides.pop(get_agent, None)
    app.dependency_overrides.pop(get_conversations, None)
    db.DATABASE_FILE = original


def ask(client, question, conversation_id=None):
    body = {"question": question}
    if conversation_id:
        body["conversation_id"] = conversation_id
    return client.post("/agent", json=body).json()


def test_a_follow_up_works_after_a_restart(client):
    container = FakeContainer()
    llm = FakeLLM([AIMessage("First answer."), AIMessage("Second answer.")])
    app.dependency_overrides[get_agent] = lambda: build_graph(llm, seasons=["2024-25"])
    app.dependency_overrides[get_conversations] = lambda: BlobConversations("unused", client=container)
    first = ask(client, "Sam Shooter 3P%?")
    assert f"{first['conversation_id']}.json" in container.files
    # A restart: a new graph and a new store, reading the same container.
    app.dependency_overrides[get_agent] = lambda: build_graph(llm, seasons=["2024-25"])
    app.dependency_overrides[get_conversations] = lambda: BlobConversations("unused", client=container)
    second = ask(client, "and Sid Kick?", first["conversation_id"])
    assert second["answer"] == "Second answer."
    assert any(m.text == "First answer." for m in llm.calls[1][1])


def test_only_the_last_turns_are_kept(client):
    store = MemoryConversations()
    questions = MAX_TURNS + 2
    llm = FakeLLM([AIMessage(f"Answer {n}.") for n in range(questions)])
    app.dependency_overrides[get_agent] = lambda: build_graph(llm, seasons=["2024-25"])
    app.dependency_overrides[get_conversations] = lambda: store
    conversation_id = ask(client, "Question 0?")["conversation_id"]
    for n in range(1, questions):
        ask(client, f"Question {n}?", conversation_id)
    saved = [m.text for m in store.load(conversation_id) if isinstance(m, HumanMessage)]
    assert saved == [f"Question {n}?" for n in range(questions - MAX_TURNS, questions)]


def test_steps_carry_data_for_the_cards_but_the_store_does_not(client):
    store = MemoryConversations()
    llm = FakeLLM([AIMessage("", tool_calls=[call("query_stats", {"player": "Sam Shooter", "stats": ["fg3_pct"],
                                                                  "season": "2024-25"})]),
                   AIMessage("Sam Shooter scored.")])
    app.dependency_overrides[get_agent] = lambda: build_graph(llm, seasons=["2024-25"])
    app.dependency_overrides[get_conversations] = lambda: store
    body = ask(client, "Sam Shooter points?")
    data = body["steps"][0]["data"]
    assert data["kind"] == "query" and data["result"]["subject"] == "Sam Shooter"
    assert "summary" in data["result"] and "teams" in data
    saved = [m for m in store.load(body["conversation_id"]) if isinstance(m, ToolMessage)]
    assert saved and all(m.artifact is None for m in saved)


def test_a_broken_store_still_answers(client):
    app.dependency_overrides[get_agent] = lambda: build_graph(FakeLLM([AIMessage("Answer.")]), seasons=["2024-25"])
    app.dependency_overrides[get_conversations] = lambda: BrokenStore()
    body = ask(client, "Sam Shooter 3P%?", "some-id")
    assert body["status"] == "answered" and body["answer"] == "Answer."
