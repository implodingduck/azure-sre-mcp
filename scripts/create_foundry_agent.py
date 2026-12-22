"""Create and configure a Copilot-harness agent."""

import argparse
import os
from urllib.parse import quote

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import (
    MCPTool,
    MCPToolFilter,
    MCPToolRequireApproval,
    MicrosoftCopilotHarness,
    PromptAgentDefinition,
)
from azure.core.rest import HttpRequest
from azure.identity import DefaultAzureCredential


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} must be set")
    return value


def definition(model: str, server_url: str | None = None, connection: str | None = None):
    tools = []
    if server_url and connection:
        tools.append(
            MCPTool(
                server_label="azure_sre",
                server_url=server_url,
                project_connection_id=connection,
                require_approval=MCPToolRequireApproval(
                    always=MCPToolFilter(tool_names=["create_thread", "send_message"]),
                    never=MCPToolFilter(
                        tool_names=[
                            "list_threads",
                            "get_thread",
                            "list_messages",
                            "list_approvals",
                            "wait_for_investigation",
                        ]
                    ),
                ),
            )
        )
    return PromptAgentDefinition(
        model=model,
        harness=MicrosoftCopilotHarness(),
        instructions=(
            "Help users investigate Azure reliability issues using the Azure SRE Agent tools. "
            "After starting or continuing an investigation, automatically call "
            "wait_for_investigation with the thread ID and the initiating user message ID. "
            "For a new thread use create_thread's data.startMessage.id. If necessary, "
            "use list_messages to find the latest user message ID. On in_progress, wait again "
            "while the current turn permits; if still running, tell the user it is in progress. "
            "On completed, report the SRE response and evidence. On authorization_required "
            "or approval_required, explain the request and direct the user to review it in "
            "the Azure SRE Agent thread. Never approve it on the user's behalf. "
            "Do not claim an investigation is complete until its results show that it is. "
            "Report errors, incomplete histories, and superseded requests. "
            "Never claim an action was approved or performed without evidence."
        ),
        tools=tools,
    )


def configure(project, endpoint: str, name: str, mcp_client_id: str, mcp_scope_id: str):
    base = endpoint.rstrip("/")
    agent_url = f"{base}/agents/{quote(name, safe='')}?api-version=v1"
    response = project.send_request(HttpRequest("GET", agent_url))
    response.raise_for_status()
    agent = response.json()
    schemes = agent["agent_endpoint"]["authorization_schemes"]
    blueprint_name = agent["blueprint_reference"]["blueprint_id"]
    if not any(scheme["type"] == "AgentBlueprint" for scheme in schemes):
        response = project.send_request(
            HttpRequest(
                "PATCH",
                agent_url,
                headers={"Content-Type": "application/merge-patch+json"},
                json={
                    "agent_endpoint": {
                        "authorization_schemes": [
                            *schemes,
                            {"type": "AgentBlueprint", "isolation_key_source": {"kind": "Entra"}},
                        ]
                    }
                },
            )
        )
        response.raise_for_status()
    blueprint_url = (
        f"{base}/managedAgentIdentityBlueprints/{quote(blueprint_name, safe='')}"
        "?api-version=2025-05-01"
    )
    response = project.send_request(
        HttpRequest(
            "PATCH",
            blueprint_url,
            json={
                "requiredResourceAccess": [
                    {
                        "resourceAppId": mcp_client_id,
                        "resourceAccess": [{"id": mcp_scope_id, "type": "Scope"}],
                    }
                ],
                "inheritablePermissions": [
                    {
                        "resourceAppId": mcp_client_id,
                        "inheritableScopes": {
                            "@odata.type": "#microsoft.graph.allAllowedScopes",
                            "kind": "allAllowed",
                        },
                    }
                ],
            },
        )
    )
    response.raise_for_status()
    print(f"Configured blueprint {blueprint_name} ({agent['blueprint']['client_id']})")
    print(f"Agent identity client ID: {agent['instance_identity']['client_id']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=["bootstrap", "configure", "attach"], help="Agent setup step"
    )
    args = parser.parse_args()
    endpoint = required("FOUNDRY_PROJECT_ENDPOINT")
    name = required("FOUNDRY_AGENT_NAME")

    with DefaultAzureCredential() as credential:
        with AIProjectClient(endpoint=endpoint, credential=credential, allow_preview=True) as project:
            if args.mode == "configure":
                configure(project, endpoint, name, required("MCP_CLIENT_ID"), required("MCP_SCOPE_ID"))
                return
            model = required("FOUNDRY_MODEL")
            if args.mode == "attach":
                server_url = required("MCP_SERVER_URL")
                connection = required("FOUNDRY_MCP_CONNECTION")
                project.connections.get(connection)
                agent_definition = definition(model, server_url, connection)
            else:
                agent_definition = definition(model)
            agent = project.agents.create_version(agent_name=name, definition=agent_definition)
            print(f"Agent {agent.name}, version {agent.version}")


if __name__ == "__main__":
    main()
