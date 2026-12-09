"""POST /chat: one user message in, a Server-Sent Events stream out (see events.py)."""

import logging
from collections.abc import AsyncIterator
from functools import cache
from typing import Annotated

from azure.ai.projects.aio import AIProjectClient
from azure.identity.aio import DefaultAzureCredential
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openai import APIStatusError, AsyncOpenAI
from pydantic import BaseModel, Field

from ..config import Settings, get_settings
from .agents import ChatAgent, DemoAgent, FoundryAgent
from .events import Done, Error
from .hivtools import HivtoolsClient

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])
SettingsDep = Annotated[Settings, Depends(get_settings)]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(None, max_length=200)


class ChatInfo(BaseModel):
    agent: str
    agent_name: str | None


@cache
def _foundry_openai_client(endpoint: str) -> AsyncOpenAI:
    """One client per process. Agents need Entra ID auth, so this uses your `az login`
    locally and a managed identity when deployed (role: Azure AI User on the project)."""
    project = AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())
    return project.get_openai_client()


def get_agent(s: SettingsDep) -> ChatAgent:
    hivtools = HivtoolsClient(s.hivtools_api_url, s.hivtools_api_token)
    if s.chat_agent == "demo":
        return DemoAgent(hivtools)
    if not s.foundry_project_endpoint:
        raise HTTPException(503, "Foundry agent not configured: set FOUNDRY_PROJECT_ENDPOINT")
    return FoundryAgent(
        _foundry_openai_client(s.foundry_project_endpoint),
        hivtools,
        agent_name=s.foundry_agent_name,
        agent_version=s.foundry_agent_version,
        max_tool_rounds=s.chat_max_tool_rounds,
    )


@router.get("/chat/info", response_model=ChatInfo)
def chat_info(s: SettingsDep) -> ChatInfo:
    """Which agent /chat talks to, so the UI can say when it is the offline demo."""
    return ChatInfo(agent=s.chat_agent, agent_name=s.foundry_agent_name if s.chat_agent == "foundry" else None)


@router.post("/chat", response_class=StreamingResponse)
async def chat(req: ChatRequest, agent: Annotated[ChatAgent, Depends(get_agent)]) -> StreamingResponse:
    """Send one message to the HIV estimates agent. Streams `conversation`, `text`, `tool`,
    `chart`, `error` and finally `done` events. Send the conversation id back to continue."""

    async def stream() -> AsyncIterator[str]:
        try:
            async for event in agent.stream_turn(req.message, req.conversation_id):
                yield event.sse()
        except Exception as exc:  # the stream has started, so errors must travel as events
            logger.exception("chat turn failed")
            yield Error(_describe(exc)).sse()
        yield Done().sse()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _describe(exc: Exception) -> str:
    if isinstance(exc, APIStatusError):
        message = exc.body.get("message") if isinstance(exc.body, dict) else None
        hint = " Check you are signed in (`az login`) with access to the project." if exc.status_code in (401, 403) else ""
        return f"Foundry returned {exc.status_code}: {message or exc.message}.{hint}"
    if type(exc).__name__ in ("ClientAuthenticationError", "CredentialUnavailableError"):
        return "Could not get an Azure token for Foundry. Run `az login`, or give the app a managed identity."
    return f"Something went wrong: {type(exc).__name__}"
