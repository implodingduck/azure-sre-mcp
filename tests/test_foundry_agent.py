import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

pytest.importorskip("azure.ai.projects")
spec = importlib.util.spec_from_file_location(
    "create_foundry_agent", Path(__file__).parents[1] / "scripts" / "create_foundry_agent.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_harness_agent_definition_with_mcp_connection():
    agent = module.definition("model", "https://example.test/mcp", "connection")
    assert agent.harness.type == "microsoft_copilot_preview"
    assert agent.model == "model"
    assert len(agent.tools) == 1
    tool = agent.tools[0]
    assert tool.server_url == "https://example.test/mcp"
    assert tool.project_connection_id == "connection"
    assert tool.require_approval.always.tool_names == ["create_thread", "send_message"]
    assert tool.require_approval.never.tool_names == [
        "list_threads",
        "get_thread",
        "list_messages",
        "list_approvals",
        "wait_for_investigation",
    ]


def test_bootstrap_agent_has_no_mcp_connection():
    assert not module.definition("model").tools


@pytest.mark.parametrize("already_configured", [False, True])
def test_configure_preserves_endpoint_schemes_and_declares_scope(already_configured):
    schemes = [{"type": "Entra", "isolation_key_source": {"kind": "Entra"}}]
    if already_configured:
        schemes.append({"type": "AgentBlueprint", "token_validation_rules": {"allowed_clients": ["client"]}})
    get_response = Mock()
    get_response.json.return_value = {
        "agent_endpoint": {"authorization_schemes": schemes},
        "blueprint_reference": {"blueprint_id": "blueprint"},
        "blueprint": {"client_id": "blueprint-client"},
        "instance_identity": {"client_id": "agent-client"},
    }
    project = Mock()
    project.send_request.side_effect = [get_response] + [
        Mock() for _ in range(1 if already_configured else 2)
    ]

    module.configure(project, "https://example.test/project", "agent", "mcp", "scope")

    requests = [call.args[0] for call in project.send_request.call_args_list]
    assert len(requests) == (2 if already_configured else 3)
    if not already_configured:
        endpoint_patch = json.loads(requests[1].content)
        assert endpoint_patch["agent_endpoint"]["authorization_schemes"] == [
            *schemes,
            {"type": "AgentBlueprint", "isolation_key_source": {"kind": "Entra"}},
        ]
    blueprint_patch = json.loads(requests[-1].content)
    assert blueprint_patch["requiredResourceAccess"] == [
        {"resourceAppId": "mcp", "resourceAccess": [{"id": "scope", "type": "Scope"}]}
    ]
    assert blueprint_patch["inheritablePermissions"][0]["resourceAppId"] == "mcp"


def test_configure_surfaces_failed_requests():
    response = Mock()
    response.raise_for_status.side_effect = RuntimeError("request failed")
    project = Mock()
    project.send_request.return_value = response
    with pytest.raises(RuntimeError, match="request failed"):
        module.configure(project, "https://example.test", "agent", "mcp", "scope")
