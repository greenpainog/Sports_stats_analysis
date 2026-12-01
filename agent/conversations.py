"""Where /agent keeps each conversation's messages between questions.

On Azure the app sleeps when idle and restarts after each daily upload and each deploy, which
wipes anything kept in memory. So there each conversation is one small JSON file in a private
Blob Storage container (a lifecycle rule in infra/main.bicep deletes them after 30 days). On a
PC and in tests they stay in memory, as before.

    SPORTS_CONVERSATIONS_URL  https://<account>.blob.core.windows.net/conversations
Set: the blob store (the app signs in as its managed identity, like database/remote.py).
Not set: the memory store.

Only the last MAX_TURNS questions (and their tool calls and answers) are saved: the agent
reads no more than that, and it keeps each file small.
"""
import json
import logging
import os
import re

from langchain_core.messages import messages_from_dict, messages_to_dict

CONVERSATIONS_URL_SETTING = "SPORTS_CONVERSATIONS_URL"
# The id becomes a file name, so only plain characters (the API checks the same pattern).
VALID_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

log = logging.getLogger(__name__)


def _check(conversation_id):
    if not VALID_ID.match(conversation_id or ""):
        raise ValueError("conversation_id may only use letters, digits, - and _ (up to 64).")


class MemoryConversations:
    """In this process only: lost on restart. Used on a PC and in tests."""

    def __init__(self):
        self._saved = {}

    def load(self, conversation_id):
        _check(conversation_id)
        return messages_from_dict(json.loads(self._saved.get(conversation_id, "[]")))

    def save(self, conversation_id, messages):
        _check(conversation_id)
        self._saved[conversation_id] = json.dumps(messages_to_dict(messages))


class BlobConversations:
    """One JSON file per conversation in a Blob Storage container."""

    def __init__(self, container_url, client=None):
        if client is None:
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import ContainerClient

            client = ContainerClient.from_container_url(container_url, credential=DefaultAzureCredential())
        self.container = client

    def _blob(self, conversation_id):
        _check(conversation_id)
        return self.container.get_blob_client(f"{conversation_id}.json")

    def load(self, conversation_id):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            data = self._blob(conversation_id).download_blob().readall()
        except ResourceNotFoundError:
            return []  # a new conversation
        return messages_from_dict(json.loads(data))

    def save(self, conversation_id, messages):
        from azure.storage.blob import ContentSettings

        self._blob(conversation_id).upload_blob(
            json.dumps(messages_to_dict(messages)), overwrite=True,
            content_settings=ContentSettings(content_type="application/json"))


def conversation_store(container_url=None):
    """The blob store when SPORTS_CONVERSATIONS_URL is set, else the memory store."""
    container_url = container_url or os.environ.get(CONVERSATIONS_URL_SETTING)
    if container_url:
        log.info("Keeping /agent conversations in %s", container_url)
        return BlobConversations(container_url)
    return MemoryConversations()
