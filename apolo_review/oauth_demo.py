"""OAuth discovery and a tightly scoped authenticated read-only pilot."""
import hashlib
import logging
import os
from urllib.parse import urlsplit

import jwt
from starlette.responses import JSONResponse

from advanced import plan_for
from connector_core import FinanceConnector
from mcp_server import build_app
from private_read_relay import PilotConnector, PrivateReadRelay
from review_api import ApiError

DEMO_ID = "connector-demo-2026"
DEMO = {"title": "Synthetic MCP check", "date": "2026-12-14", "amount": 12345,
        "currency": "COP", "type": "debit", "status": "pending"}


class DemoStore:
    def lookup(self, mid):
        return {"transaction": DEMO.copy(), "version": "synthetic-v1", "synthetic": True}

    def advanced_preview(self, mid, changes):
        patch = plan_for(DEMO, changes)
        return {"version": "synthetic-v1", "before": {k: DEMO[k] for k in patch},
                "after": patch, "synthetic": True}


def build_jwt_auth(issuer, resource, jwks, allowed_subject=None):
    def authenticate(value):
        scheme, _, token = value.partition(" ")
        if scheme.lower() != "bearer" or not 0 < len(token) <= 8192:
            raise ApiError(401, "authentication_required")
        try:
            if token.count(".") != 2:
                logging.warning("Finance demo OAuth: bearer format is not JWT")
                raise jwt.InvalidTokenError()
            header = jwt.get_unverified_header(token)
            if header.get("typ") != "at+jwt" or header.get("alg") != "RS256":
                logging.warning("Finance demo OAuth: JWT type or algorithm rejected")
                raise jwt.InvalidTokenError()
            key = jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=["RS256"], issuer=issuer, audience=resource,
                                options={"require": ["exp", "iat", "iss", "aud", "sub"]})
            if claims["aud"] not in (resource, [resource]):
                raise jwt.InvalidTokenError()
        except (jwt.PyJWTError, ValueError, UnicodeError) as error:
            logging.warning("Finance demo OAuth: access token rejected (%s)", type(error).__name__)
            raise ApiError(401, "invalid_access_token") from None
        if not isinstance(claims["sub"], str) or not claims["sub"] or (
            allowed_subject and claims["sub"] != allowed_subject
        ):
            raise ApiError(403, "identity_not_authorized")
        return claims["sub"]
    return authenticate


def create_app():
    issuer, resource = os.environ["MCP_OAUTH_ISSUER"].rstrip("/"), os.environ["MCP_RESOURCE_URL"]
    info = urlsplit(resource)
    if not issuer.startswith("https://") or info.scheme != "https" or info.path != "/mcp":
        raise ValueError("Expected HTTPS OAuth issuer and /mcp resource")
    metadata_path = "/.well-known/oauth-protected-resource/mcp"
    metadata_url = f"https://{info.netloc}{metadata_path}"
    jwks = jwt.PyJWKClient(issuer + "/.well-known/jwks.json", timeout=4)
    owner = os.environ.get("MCP_OWNER_SUBJECT")
    relay = None
    if os.environ.get("MCP_REAL_READ_URL"):
        if not owner:
            raise ValueError("Real lookup is disabled unless an exact owner subject is pinned")
        from google.auth.transport.requests import Request
        from google.oauth2.id_token import fetch_id_token
        import requests

        imported = os.environ.get("MCP_REAL_IMPORTED") == "1"
        relay = PrivateReadRelay(
            endpoint=os.environ["MCP_REAL_READ_URL"], audience=os.environ["MCP_REAL_READ_AUDIENCE"],
            scope=None if imported else os.environ["MCP_REAL_READ_SHA256"],
            until=None if imported else int(os.environ["MCP_REAL_READ_UNTIL"]),
            imported=imported, allow_review=os.environ.get("MCP_REAL_REVIEW_WRITES") == "1",
            allow_advanced=os.environ.get("MCP_REAL_ADVANCED_WRITES") == "1",
            post=requests.post, mint=lambda audience: fetch_id_token(Request(), audience),
        )
    demo = FinanceConnector(DemoStore(), read_scope=hashlib.sha256(DEMO_ID.encode()).hexdigest())
    app = build_app(PilotConnector(demo, DEMO_ID, relay), build_jwt_auth(issuer, resource, jwks, owner),
                    allowed_hosts=[info.netloc], discovery_only_without_token=True)

    async def oauth_resource(scope, receive, send):
        if scope["type"] == "http" and scope.get("path") in (
            metadata_path, "/.well-known/oauth-protected-resource",
        ) and scope.get("method") == "GET":
            return await JSONResponse({"resource": resource, "authorization_servers": [issuer],
                                       "bearer_methods_supported": ["header"],
                                       "scopes_supported": ["openid", "email", "offline_access"]},
                                      headers={"Cache-Control": "public, max-age=300"})(scope, receive, send)

        async def challenge(message):
            if message["type"] == "http.response.start" and message.get("status") == 401:
                message = {**message, "headers": [*message.get("headers", []),
                           (b"www-authenticate", f'Bearer resource_metadata="{metadata_url}", scope="openid"'.encode())]}
            await send(message)
        return await app(scope, receive, challenge)

    return oauth_resource
