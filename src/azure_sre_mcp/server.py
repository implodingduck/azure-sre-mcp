"""MCP tools for Azure SRE Agent conversations."""

import os
import re
import time
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
import jwt
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential, OnBehalfOfCredential
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

SCOPE = "https://azuresre.dev/.default"
FEDERATION_SCOPE = "api://AzureADTokenExchange/.default"
mcp = FastMCP("Azure SRE Agent")


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} must be set")
    return value


def _endpoint() -> str:
    endpoint = _required_env("SRE_AGENT_ENDPOINT").rstrip("/")
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.azuresre\.ai", parsed.hostname)
        or parsed.netloc != parsed.hostname
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("SRE_AGENT_ENDPOINT must be an HTTPS *.azuresre.ai origin")
    return endpoint


def _segment(value: str) -> str:
    if not value.strip() or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError("Resource identifiers must be non-empty path segments")
    return quote(value, safe="")


def _message(text: str, agent: str | None = None) -> dict[str, str]:
    if not text.strip():
        raise ValueError("Message text must not be empty")
    message = {
        "text": text,
        "userId": os.environ.get("SRE_USER_ID", "mcp-user"),
        "displayName": os.environ.get("SRE_USER_DISPLAY_NAME", "MCP User"),
    }
    if agent:
        message["agent"] = agent
    return message


def _client_assertion() -> str:
    with ManagedIdentityCredential(client_id=_required_env("MCP_MANAGED_IDENTITY_CLIENT_ID")) as identity:
        return identity.get_token(FEDERATION_SCOPE).token


def _credential(ctx: Context | None) -> DefaultAzureCredential | OnBehalfOfCredential:
    if os.environ.get("MCP_TRANSPORT", "stdio") == "stdio":
        return DefaultAzureCredential()
    request = ctx.request_context.request if ctx else None
    authorization = request.headers.get("authorization", "") if request else ""
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise ValueError("A delegated bearer token is required")
    # Container Apps authenticates the token; Entra verifies it again during OBO.
    try:
        claims = jwt.decode(token.strip(), options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise ValueError("A valid delegated bearer token is required") from exc
    scopes = claims.get("scp")
    if not isinstance(scopes, str) or "access_as_user" not in scopes.split():
        raise ValueError("The bearer token must include the access_as_user scope")
    return OnBehalfOfCredential(
        tenant_id=_required_env("MCP_TENANT_ID"),
        client_id=_required_env("MCP_CLIENT_ID"),
        client_assertion_func=_client_assertion,
        user_assertion=token.strip(),
    )


def _request(
    method: str, path: str, body: dict[str, Any] | None = None, ctx: Context | None = None
) -> dict[str, Any]:
    endpoint = _endpoint()
    with _credential(ctx) as credential:
        try:
            token = credential.get_token(SCOPE).token
        except ClientAuthenticationError as exc:
            raise RuntimeError("Could not obtain an SRE Agent token for the caller") from exc
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.request(
                method,
                endpoint + path,
                headers={"Authorization": f"Bearer {token}"},
                json=body,
            )
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"SRE Agent API returned HTTP {response.status_code}")
    if not response.content:
        return {"status_code": response.status_code, "data": None}
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("SRE Agent API returned a non-JSON response") from exc
    return {"status_code": response.status_code, "data": data}


READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)


@mcp.tool(annotations=READ_ONLY)
def list_threads(ctx: Context | None = None) -> dict[str, Any]:
    """List SRE Agent conversation threads. Returns the API response, including pagination."""
    return _request("GET", "/api/v1/threads", ctx=ctx)


@mcp.tool(annotations=READ_ONLY)
def get_thread(thread_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """Get a thread and its current status."""
    return _request("GET", f"/api/v1/threads/{_segment(thread_id)}", ctx=ctx)


@mcp.tool(annotations=READ_ONLY)
def list_messages(thread_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """Get messages in a thread, including agent replies and interactive requests."""
    return _request("GET", f"/api/v1/threads/{_segment(thread_id)}/messages", ctx=ctx)


@mcp.tool(annotations=WRITE)
def create_thread(message: str, ctx: Context | None = None) -> dict[str, Any]:
    """Start a thread. The agent may take actions and continue working after this returns."""
    body = {"startMessage": _message(message, _required_env("SRE_AGENT_NAME"))}
    return _request("POST", "/api/v1/threads", body, ctx=ctx)


@mcp.tool(annotations=WRITE)
def send_message(thread_id: str, message: str, ctx: Context | None = None) -> dict[str, Any]:
    """Send a message; the agent may take actions. Read the thread later for the response."""
    return _request("POST", f"/api/v1/threads/{_segment(thread_id)}/messages", _message(message), ctx)


@mcp.tool(annotations=READ_ONLY)
def list_approvals(thread_id: str, ctx: Context | None = None) -> dict[str, Any]:
    """List pending approvals for a thread; this tool does not approve actions."""
    return _request("GET", f"/api/v1/approvals/{_segment(thread_id)}", ctx=ctx)


@mcp.tool(annotations=READ_ONLY)
def wait_for_investigation(
    thread_id: str, after_message_id: str, wait_seconds: int = 20, ctx: Context | None = None
) -> dict[str, Any]:
    """Wait briefly for an SRE reply or an authorization/approval request.

    Set after_message_id to the user's message ID for this investigation. For a new
    thread, this is create_thread's data.startMessage.id. Returns in_progress if
    the reply is not ready; call again with the same IDs to continue waiting.
    """
    path = f"/api/v1/threads/{_segment(thread_id)}/messages"
    if not after_message_id.strip():
        raise ValueError("after_message_id must not be empty")
    if not 0 <= wait_seconds <= 20:
        raise ValueError("wait_seconds must be between 0 and 20")
    deadline = time.monotonic() + wait_seconds

    while True:
        data = _request("GET", path, ctx=ctx)["data"]
        if not isinstance(data, dict) or not isinstance(data.get("value"), list):
            raise RuntimeError("SRE Agent returned an unexpected messages response")
        messages = data["value"]
        if any(not isinstance(message, dict) for message in messages):
            raise RuntimeError("SRE Agent returned an unexpected message")
        result: dict[str, Any] = {
            "thread_id": thread_id,
            "after_message_id": after_message_id,
            "state": data.get("state"),
        }
        if data.get("nextLink") or data.get("@odata.nextLink"):
            return {
                **result,
                "status": "incomplete",
                "user_action": "Review the complete message history in Azure SRE Agent.",
            }
        anchor = next(
            (index for index, message in enumerate(messages) if message.get("id") == after_message_id),
            None,
        )
        if anchor is not None:
            later = messages[anchor + 1 :]
            if any((message.get("author") or {}).get("role") == "User" for message in later):
                return {**result, "status": "superseded"}
            pending = []
            for message in later:
                for kind, details in message.items():
                    if isinstance(details, dict) and details.get("status") == "PendingAuthorization":
                        pending.append(
                            {
                                "type": kind,
                                "id": details.get("id"),
                                "description": details.get("description"),
                                "command": details.get("command"),
                                "required_scopes": details.get("requiredScopes"),
                            }
                        )
            if pending:
                return {
                    **result,
                    "status": "authorization_required",
                    "requests": pending,
                    "user_action": (
                        "Open this thread in Azure SRE Agent and review the authorization request. "
                        "After authorization, continue waiting with the same message ID."
                    ),
                }
            if data.get("state") == "PendingApproval":
                return {
                    **result,
                    "status": "approval_required",
                    "approvals": list_approvals(thread_id, ctx=ctx)["data"],
                    "user_action": "Open this thread in Azure SRE Agent to review the request.",
                }
            if data.get("state") == "Idle" and later:
                last = later[-1]
                if (
                    (last.get("author") or {}).get("role") == "SREAgent"
                    and last.get("isComplete") is True
                    and isinstance(last.get("text"), str)
                    and last["text"].strip()
                ):
                    return {**result, "status": "completed", "response": last["text"]}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {**result, "status": "in_progress"}
        time.sleep(min(3, remaining))


def main() -> None:
    _endpoint()
    _required_env("SRE_AGENT_NAME")
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    if transport == "stdio":
        mcp.run(transport="stdio")
    elif transport == "streamable-http":
        for name in ("MCP_TENANT_ID", "MCP_CLIENT_ID", "MCP_MANAGED_IDENTITY_CLIENT_ID"):
            _required_env(name)
        mcp.settings.host = "0.0.0.0"
        mcp.settings.port = int(os.environ.get("PORT", "8000"))
        mcp.settings.stateless_http = True
        mcp.settings.json_response = True
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        )
        mcp.run(transport="streamable-http")
    else:
        raise ValueError("MCP_TRANSPORT must be stdio or streamable-http")


if __name__ == "__main__":
    main()
