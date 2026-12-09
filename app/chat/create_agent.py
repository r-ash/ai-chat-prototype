"""Create (or add a new version of) the HIV estimates agent in Foundry Agent Service.

    uv run create-agent            # creates a new version; needs `az login`
    uv run create-agent --print    # prints the definition only, no Azure calls

Defining the agent here rather than only in the portal keeps the instructions and the
show_chart schema in git, next to the code that handles show_chart, so they cannot drift.
The portal shows each version this creates, and the playground works with it as usual.
"""

import argparse
import json
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import FunctionTool, MCPTool, PromptAgentDefinition, RaiConfig
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential

from app.config import Settings
from app.chat.charts import tool_definition

INSTRUCTIONS = Path(__file__).parent.parent.parent / "agent" / "instructions.md"
MCP_TOOLS = ["search_hiv_metadata", "get_hiv_data"]


def build_definition(s: Settings, mcp_connection_id: str | None = None) -> PromptAgentDefinition:
    """mcp_connection_id: the full ID of the project connection holding the MCP token."""
    chart = tool_definition()
    mcp = MCPTool(
        server_label="hivtools",
        server_url=s.hivtools_mcp_url,
        server_description="Modelled HIV estimates (Naomi, Spectrum, SHIPP) and the metadata to query them.",
        allowed_tools=MCP_TOOLS,  # only these two, even if the server grows more tools
        require_approval="never",  # both are read-only
        **({"project_connection_id": mcp_connection_id} if mcp_connection_id else {}),
    )
    definition = PromptAgentDefinition(
        model=s.foundry_agent_model,
        instructions=INSTRUCTIONS.read_text(),
        tools=[
            mcp,
            FunctionTool(name=chart["name"], description=chart["description"], parameters=chart["parameters"], strict=False),
        ],
    )
    if s.foundry_guardrail:
        definition.rai_config = RaiConfig(rai_policy_name=s.foundry_guardrail)
    return definition


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--print", action="store_true", help="print the definition instead of creating it")
    args = parser.parse_args()

    s = Settings()
    if args.print:
        definition = build_definition(s, s.foundry_mcp_connection)
        print(json.dumps(definition.as_dict(), indent=2))
        return
    if not s.foundry_project_endpoint:
        raise SystemExit("Set FOUNDRY_PROJECT_ENDPOINT in .env first.")
    if not s.hivtools_mcp_url:
        raise SystemExit("Set HIVTOOLS_MCP_URL in .env first.")
    if not s.foundry_mcp_connection:
        print("Warning: FOUNDRY_MCP_CONNECTION is not set, so Foundry will call the MCP server without a token.")

    with AIProjectClient(endpoint=s.foundry_project_endpoint, credential=DefaultAzureCredential()) as project:
        connection_id = None
        if s.foundry_mcp_connection:
            # Accept the connection's name (as shown in the portal) and pass Foundry its full ID.
            name = s.foundry_mcp_connection.rstrip("/").rsplit("/", 1)[-1]
            try:
                connection_id = project.connections.get(name).id
            except ResourceNotFoundError:
                raise SystemExit(f"No connection named {name!r} in this project (FOUNDRY_MCP_CONNECTION).")
            print(f"Using connection {connection_id}")
        agent = project.agents.create_version(
            agent_name=s.foundry_agent_name,
            definition=build_definition(s, connection_id),
            description="Answers questions about modelled HIV estimates using the hivtools MCP server.",
        )
    print(f"Created {agent.name} version {agent.version}")


if __name__ == "__main__":
    main()
