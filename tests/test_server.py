import asyncio
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.transport_security import TransportSecuritySettings
from starlette.testclient import TestClient

from azure_sre_mcp import server


@pytest.fixture
def api(monkeypatch):
    requests = []
    responses = []
    monkeypatch.setenv("SRE_AGENT_ENDPOINT", "https://agent.example.eastus.azuresre.ai/")
    monkeypatch.setenv("SRE_AGENT_NAME", "my-agent")
    monkeypatch.delenv("SRE_USER_ID", raising=False)
    monkeypatch.delenv("SRE_USER_DISPLAY_NAME", raising=False)

    class Credential:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_token(self, scope):
            assert scope == "https://azuresre.dev/.default"
            return SimpleNamespace(token="test-token")

    def handle(request):
        requests.append(request)
        return responses.pop(0)

    client_class = httpx.Client
    monkeypatch.setattr(server, "DefaultAzureCredential", Credential)
    monkeypatch.setattr(
        server.httpx, "Client", lambda **kwargs: client_class(transport=httpx.MockTransport(handle))
    )
    return requests, responses


def test_create_thread_and_send_message(api):
    requests, responses = api
    responses.extend([httpx.Response(200, json={"id": "thread1"}), httpx.Response(202)])
    result = server.create_thread("Investigate the outage")
    assert result["data"] == {"id": "thread1"}
    assert requests[0].method == "POST"
    assert str(requests[0].url) == "https://agent.example.eastus.azuresre.ai/api/v1/threads"
    assert requests[0].headers["Authorization"] == "Bearer test-token"
    assert json.loads(requests[0].content) == {
        "startMessage": {
            "text": "Investigate the outage",
            "userId": "mcp-user",
            "displayName": "MCP User",
            "agent": "my-agent",
        }
    }

    assert server.send_message("thread1", "More details")["status_code"] == 202
    assert json.loads(requests[1].content)["text"] == "More details"


def test_send_and_read_routes(api):
    requests, responses = api
    responses.append(httpx.Response(200, json={"value": []}))
    assert server.send_message("thread 1", "More details")["data"] == {"value": []}
    assert requests[0].url.raw_path == b"/api/v1/threads/thread%201/messages"
    assert json.loads(requests[0].content)["text"] == "More details"


@pytest.mark.parametrize(
    ("function", "path"),
    [
        (lambda: server.list_threads(), "/api/v1/threads"),
        (lambda: server.get_thread("abc"), "/api/v1/threads/abc"),
        (lambda: server.list_messages("abc"), "/api/v1/threads/abc/messages"),
        (lambda: server.list_approvals("abc"), "/api/v1/approvals/abc"),
    ],
)
def test_read_routes(api, function, path):
    requests, responses = api
    responses.append(httpx.Response(200, json={"value": [{"id": "1"}], "nextLink": "next"}))
    assert function()["data"]["nextLink"] == "next"
    assert requests[0].method == "GET"
    assert requests[0].url.path == path


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://agent.azuresre.ai",
        "https://azuresre.ai",
        "https://agent.azuresre.ai.evil.test",
        "https://user@agent.azuresre.ai",
        "https://agent.azuresre.ai:443",
        "https://agent.azuresre.ai/path",
        "https://agent.azuresre.ai?x=y",
    ],
)
def test_reject_invalid_endpoint(monkeypatch, endpoint):
    monkeypatch.setenv("SRE_AGENT_ENDPOINT", endpoint)
    with pytest.raises(ValueError, match="HTTPS"):
        server._endpoint()


@pytest.mark.parametrize("identifier", ["", " ", ".", "..", "a/b", "a\\b"])
def test_reject_invalid_identifier(identifier):
    with pytest.raises(ValueError):
        server.get_thread(identifier)


def test_http_errors_do_not_expose_body(api):
    _, responses = api
    responses.append(httpx.Response(403, text="sensitive data"))
    with pytest.raises(RuntimeError, match="HTTP 403") as error:
        server.list_threads()
    assert "sensitive data" not in str(error.value)


def test_redirect_is_an_error(api):
    _, responses = api
    responses.append(httpx.Response(302, headers={"Location": "https://example.com"}))
    with pytest.raises(RuntimeError, match="HTTP 302"):
        server.list_threads()


def test_empty_message_is_rejected(monkeypatch):
    monkeypatch.setenv("SRE_AGENT_NAME", "my-agent")
    with pytest.raises(ValueError, match="Message text"):
        server.create_thread(" ")


def _message_event(id, role, text=None, **extra):
    return {"id": id, "author": {"role": role}, "text": text, "isComplete": True, **extra}


def test_wait_reports_pending_authorization_without_approving(api):
    requests, responses = api
    responses.append(
        httpx.Response(
            200,
            json={
                "state": "PendingApproval",
                "value": [
                    _message_event("start", "User", "Investigate"),
                    _message_event(
                        "event",
                        "SREAgent",
                        azCliExecution={
                            "id": "request",
                            "status": "PendingAuthorization",
                            "description": "Read registry tags",
                            "command": "az acr repository show-tags",
                            "requiredScopes": "https://containerregistry.azure.net/.default",
                        },
                    ),
                ],
            },
        )
    )
    result = server.wait_for_investigation("thread", "start", wait_seconds=0)
    assert result["status"] == "authorization_required"
    assert result["requests"][0]["required_scopes"] == "https://containerregistry.azure.net/.default"
    assert result["requests"][0]["command"] == "az acr repository show-tags"
    assert len(requests) == 1


def test_wait_returns_completed_reply_for_current_message(api):
    _, responses = api
    responses.append(
        httpx.Response(
            200,
            json={
                "state": "Idle",
                "value": [
                    _message_event("old", "SREAgent", "Old result"),
                    _message_event("start", "User", "Investigate"),
                    _message_event("final", "SREAgent", "Current result"),
                ],
            },
        )
    )
    result = server.wait_for_investigation("thread", "start", wait_seconds=0)
    assert result["status"] == "completed"
    assert result["response"] == "Current result"


@pytest.mark.parametrize(
    "messages",
    [
        [_message_event("old", "SREAgent", "Old result")],
        [_message_event("start", "User", "Investigate")],
        [_message_event("start", "User"), _message_event("event", "SREAgent")],
        [
            _message_event("start", "User"),
            _message_event("final", "SREAgent", "Partial", isComplete=False),
        ],
    ],
)
def test_wait_never_reports_stale_or_partial_reply_as_complete(api, messages):
    _, responses = api
    responses.append(httpx.Response(200, json={"state": "Idle", "value": messages}))
    assert server.wait_for_investigation("thread", "start", wait_seconds=0)["status"] == "in_progress"


def test_wait_polls_until_reply(api, monkeypatch):
    _, responses = api
    start = _message_event("start", "User", "Investigate")
    responses.extend(
        [
            httpx.Response(200, json={"state": "Running", "value": [start]}),
            httpx.Response(
                200,
                json={"state": "Idle", "value": [start, _message_event("reply", "SREAgent", "Done")]},
            ),
        ]
    )
    times = iter([0, 0])
    monkeypatch.setattr(server.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(server.time, "sleep", lambda seconds: None)
    assert server.wait_for_investigation("thread", "start")["response"] == "Done"


def test_wait_reports_pending_approval(api):
    requests, responses = api
    responses.extend(
        [
            httpx.Response(
                200,
                json={"state": "PendingApproval", "value": [_message_event("start", "User")]},
            ),
            httpx.Response(200, json=[{"id": "approval"}]),
        ]
    )
    result = server.wait_for_investigation("thread", "start", wait_seconds=0)
    assert result["status"] == "approval_required"
    assert result["approvals"] == [{"id": "approval"}]
    assert [request.method for request in requests] == ["GET", "GET"]


def test_wait_reports_superseded_or_paginated_history(api):
    _, responses = api
    responses.extend(
        [
            httpx.Response(
                200,
                json={"state": "Idle", "value": [_message_event("start", "User"), _message_event("new", "User")]},
            ),
            httpx.Response(
                200,
                json={"state": "Idle", "value": [_message_event("start", "User")], "nextLink": "next"},
            ),
        ]
    )
    assert server.wait_for_investigation("thread", "start", wait_seconds=0)["status"] == "superseded"
    assert server.wait_for_investigation("thread", "start", wait_seconds=0)["status"] == "incomplete"


@pytest.mark.parametrize("wait_seconds", [-1, 21])
def test_wait_rejects_out_of_range_duration(wait_seconds):
    with pytest.raises(ValueError, match="between 0 and 20"):
        server.wait_for_investigation("thread", "start", wait_seconds)


def test_http_uses_each_callers_delegated_token(monkeypatch):
    assertions = []
    outgoing_tokens = []
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("MCP_TENANT_ID", "tenant")
    monkeypatch.setenv("MCP_CLIENT_ID", "client")
    monkeypatch.setenv("MCP_MANAGED_IDENTITY_CLIENT_ID", "managed-identity")
    monkeypatch.setenv("SRE_AGENT_ENDPOINT", "https://agent.example.azuresre.ai")
    monkeypatch.setenv("SRE_AGENT_NAME", "my-agent")

    class Credential:
        def __init__(self, *, tenant_id, client_id, client_assertion_func, user_assertion):
            assert (tenant_id, client_id) == ("tenant", "client")
            assert client_assertion_func() == "workload-assertion"
            assertions.append(user_assertion)
            self.assertion = user_assertion

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_token(self, scope):
            assert scope == server.SCOPE
            return SimpleNamespace(token=f"obo-{self.assertion}")

    def handle(request):
        outgoing_tokens.append(request.headers["Authorization"])
        return httpx.Response(200, json={"value": []})

    client_class = httpx.Client
    monkeypatch.setattr(server, "OnBehalfOfCredential", Credential)
    class ManagedIdentity:
        def __init__(self, *, client_id):
            assert client_id == "managed-identity"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_token(self, scope):
            assert scope == "api://AzureADTokenExchange/.default"
            return SimpleNamespace(token="workload-assertion")

    monkeypatch.setattr(server, "ManagedIdentityCredential", ManagedIdentity)
    monkeypatch.setattr(
        server.jwt, "decode", lambda token, options: {"scp": "access_as_user"}
    )
    monkeypatch.setattr(
        server.httpx, "Client", lambda **kwargs: client_class(transport=httpx.MockTransport(handle))
    )
    monkeypatch.setattr(server.mcp.settings, "stateless_http", True)
    monkeypatch.setattr(server.mcp.settings, "json_response", True)
    monkeypatch.setattr(
        server.mcp.settings,
        "transport_security",
        TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    with TestClient(server.mcp.streamable_http_app()) as client:
        for token in ("user-one", "user-two", None):
            headers = {"Accept": "application/json, text/event-stream"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            response = client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "list_threads", "arguments": {}},
                },
            )
            assert response.status_code == 200
            assert response.json()["result"].get("isError", False) == (token is None)

    assert assertions == ["user-one", "user-two"]
    assert outgoing_tokens == ["Bearer obo-user-one", "Bearer obo-user-two"]


def test_http_rejects_token_without_delegated_scope(monkeypatch):
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")
    monkeypatch.setattr(server.jwt, "decode", lambda token, options: {"scp": "other"})
    context = SimpleNamespace(
        request_context=SimpleNamespace(
            request=SimpleNamespace(headers={"authorization": "Bearer token"})
        )
    )
    with pytest.raises(ValueError, match="access_as_user"):
        server._credential(context)


def test_http_rejects_malformed_bearer_token(monkeypatch):
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")
    context = SimpleNamespace(
        request_context=SimpleNamespace(
            request=SimpleNamespace(headers={"authorization": "Bearer invalid"})
        )
    )
    with pytest.raises(ValueError, match="valid delegated"):
        server._credential(context)


def test_stdio_mcp_discovery_and_tool_error():
    async def run():
        env = {
            **os.environ,
            "SRE_AGENT_ENDPOINT": "https://agent.example.azuresre.ai",
            "SRE_AGENT_NAME": "my-agent",
        }
        env.pop("MCP_TRANSPORT", None)
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "azure_sre_mcp.server"], env=env
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {tool.name for tool in tools.tools} == {
                    "list_threads",
                    "get_thread",
                    "list_messages",
                    "create_thread",
                    "send_message",
                    "list_approvals",
                    "wait_for_investigation",
                }
                result = await session.call_tool("get_thread", {"thread_id": "../bad"})
                assert result.isError

    asyncio.run(run())
