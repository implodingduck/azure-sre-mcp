"""Create and configure a Copilot-harness agent."""

import argparse
import os
from urllib.parse import quote

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import MCPTool, MicrosoftCopilotHarness, PromptAgentDefinition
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
                require_approval="always",
            )
        )
    return PromptAgentDefinition(
        model=model,
        harness=MicrosoftCopilotHarness(),
        instructions=(
            "Help users investigate Azure reliability issues using the Azure SRE Agent tools. "
            "Use the tools to start or continue a thread and check its messages and status. "
            "The SRE Agent can work asynchronously; do not claim an investigation is complete "
            "until its results show that it is. Report any pending approvals or errors. "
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
