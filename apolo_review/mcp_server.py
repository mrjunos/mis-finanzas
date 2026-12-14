"""Private MCP transport; never configure unauthenticated Cloud Run ingress."""
import json
import os
from contextvars import ContextVar

from advanced import OwnerGrants, ed25519_verifier
from connector_core import FinanceConnector
from review_api import ApiError, FirestoreStore, google_authenticator


def build_app(connector, authenticate, *, allowed_hosts, discovery_only_without_token=False):
    try:
        from mcp.server import MCPServer
    except ImportError:
        MCPServer = None
        from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse

    identity = ContextVar("finance_actor")
    if not allowed_hosts or any(not host or "*" in host for host in allowed_hosts):
        raise ValueError("An exact MCP host allowlist is required")
    transport = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts, allowed_origins=[],
    )
    if MCPServer:
        server = MCPServer("Mis Finanzas", version="0.1.1")
        asgi_options = {"stateless_http": True, "json_response": True, "transport_security": transport,
                        "max_request_body_size": 16384}
    else:
        server = FastMCP("Mis Finanzas", stateless_http=True, json_response=True, transport_security=transport)
        asgi_options = {}
    auth_meta = {"securitySchemes": [{"type": "oauth2", "scopes": ["openid"]}]} if discovery_only_without_token else None

    def invoke(fn, *args):
        try:
            return fn(*args)
        except ApiError as err:
            return {"ok": False, "status": err.status, "code": err.code}

    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False}, meta=auth_meta)
    def lookup_transaction(gmail_message_id: str) -> dict:
        """Consult the existing ledger record corresponding to a Gmail notification."""
        return invoke(connector.lookup, gmail_message_id)

    if connector.writable:
        @server.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}, meta=auth_meta)
        def correct_review(gmail_message_id: str, version: str, changes: dict[str, str]) -> dict:
            """Update title, category, subcategory or reviewed status on an existing record."""
            return invoke(connector.review, gmail_message_id, version, changes, identity.get())

    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False}, meta=auth_meta)
    def preview_advanced_correction(gmail_message_id: str, changes: dict) -> dict:
        """Preview proposed changes to the transaction date or COP amount. Does not write."""
        return invoke(connector.advanced_preview, gmail_message_id, changes)

    if connector.advanced_writable:
        @server.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
                     meta=auth_meta)
        def correct_advanced(gmail_message_id: str, version: str, changes: dict) -> dict:
            """Correct the exact date or integer COP amount of an existing ledger entry with audit history."""
            return invoke(connector.correct_advanced, gmail_message_id, version, changes, identity.get())

    if connector.writable and connector.grants is not None:
        @server.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False})
        def apply_advanced_correction(gmail_message_id: str, version: str, changes: dict,
                                      owner_approval: str) -> dict:
            """Apply the exact preview only with an unexpired approval signed by the owner service."""
            return invoke(connector.advanced_apply, gmail_message_id, version, changes,
                          owner_approval, identity.get())

    app = server.streamable_http_app(**asgi_options)

    async def protected(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        headers = scope.get("headers", ())
        auth = [value for key, value in headers if key.lower() == b"authorization"]
        origins = [value for key, value in headers if key.lower() == b"origin"]
        if origins:
            return await JSONResponse({"error": "origin_not_allowed"}, 403)(scope, receive, send)
        try:
            if not auth and discovery_only_without_token and scope.get("method") == "POST" and scope.get("path") == "/mcp":
                chunks = bytearray()
                while True:
                    part = await receive()
                    if part["type"] != "http.request":
                        return
                    chunks.extend(part.get("body", b""))
                    if len(chunks) > 16384:
                        return await JSONResponse({"error": "body_too_large"}, 413)(scope, receive, send)
                    if not part.get("more_body"):
                        break
                try:
                    request = json.loads(chunks)
                    method = request.get("method") if isinstance(request, dict) else None
                except (ValueError, UnicodeError, RecursionError):
                    method = None
                if method in {"initialize", "server/discover", "tools/list", "ping", "notifications/initialized"}:
                    sent = False
                    async def replay():
                        nonlocal sent
                        if sent:
                            return await receive()
                        sent = True
                        return {"type": "http.request", "body": bytes(chunks), "more_body": False}
                    return await app(scope, replay, send)
            if len(auth) != 1:
                raise ApiError(401, "authentication_required")
            actor = await run_in_threadpool(authenticate, auth[0].decode("ascii"))
        except (ApiError, UnicodeError) as err:
            return await JSONResponse(
                {"error": getattr(err, "code", "authentication_required")},
                getattr(err, "status", 401), headers={"Cache-Control": "no-store"},
            )(scope, receive, send)
        token = identity.set(actor)
        async def no_store(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                message = {**message, "headers": [*headers, (b"cache-control", b"private, no-store")]}
            await send(message)
        try:
            return await app(scope, receive, no_store)
        finally:
            identity.reset(token)

    return protected


def create_app():
    from google.cloud import firestore

    audience = os.environ["REVIEW_TOKEN_AUDIENCE"]
    db = firestore.Client(project=os.environ["REVIEW_FIRESTORE_PROJECT"])
    auth = google_authenticator(audience, os.environ["REVIEW_ACTOR_EMAIL"], os.environ["REVIEW_ACTOR_SUBJECT"])
    public_key = os.environ.get("REVIEW_OWNER_APPROVAL_PUBLIC_KEY")
    grants = OwnerGrants(ed25519_verifier(public_key.encode()), audience=audience) if public_key else None
    connector = FinanceConnector(
        FirestoreStore(db, firestore.transactional, firestore.SERVER_TIMESTAMP),
        read_scope=os.environ.get("REVIEW_PILOT_RECORD_SHA256"),
        write_scope=os.environ.get("REVIEW_WRITE_RECORD_SHA256"), grants=grants,
        imported_reads=os.environ.get("REVIEW_IMPORTED_READS") == "1",
        imported_writes=os.environ.get("REVIEW_IMPORTED_WRITES") == "1",
        imported_advanced=os.environ.get("REVIEW_IMPORTED_ADVANCED") == "1",
    )
    return build_app(connector, auth, allowed_hosts=os.environ["REVIEW_MCP_HOSTS"].split(","))
