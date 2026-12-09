from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).parent.parent


class Settings(BaseSettings):
    """Reads values from environment variables, or from a local .env file."""

    # An absolute path, so `uv run create-agent` finds .env from any directory.
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    # --- HIV chat (POST /chat) ---
    # "demo" runs a scripted, no-AI agent so the UI and charts work before Foundry is set up.
    # "foundry" talks to the agent you created in Foundry Agent Service.
    chat_agent: Literal["demo", "foundry"] = "demo"
    # Foundry portal > your project > Overview > "Project endpoint", e.g.
    # https://<resource>.services.ai.azure.com/api/projects/<project>
    # Agents only accept Microsoft Entra ID auth (no API key): run `az login` locally.
    foundry_project_endpoint: str | None = None
    foundry_agent_name: str = "hiv-estimates"
    foundry_agent_version: str | None = None  # None = latest version
    # Safety net: how many times one user message may loop back for show_chart calls.
    chat_max_tool_rounds: int = 6

    # Where the backend fetches chart data from (the hivtools-mcp REST API, not /mcp).
    hivtools_api_url: str = "http://localhost:8001"
    hivtools_api_token: str | None = None

    # --- Used only by `uv run create-agent` ---
    foundry_agent_model: str = "claude-sonnet-5-5"  # the model *deployment* name in your project
    hivtools_mcp_url: str | None = None  # what Foundry calls, so it must be public
    foundry_mcp_connection: str | None = None  # project connection holding the MCP bearer token
    foundry_guardrail: str | None = None  # optional guardrail (RAI policy) name to attach


def get_settings() -> Settings:
    return Settings()
