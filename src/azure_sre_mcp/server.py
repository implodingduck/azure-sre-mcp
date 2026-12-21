"""MCP tools for Azure SRE Agent conversations."""

import os
import re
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
