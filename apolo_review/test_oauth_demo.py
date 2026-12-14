import time
import unittest
from types import SimpleNamespace

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from oauth_demo import build_jwt_auth
except ImportError:
    jwt = None
from review_api import ApiError


@unittest.skipUnless(jwt, "Install requirements-mcp.txt for OAuth tests")
class OAuthTest(unittest.TestCase):
    def test_oauth_resource_issuer_and_owner_are_pinned(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _: SimpleNamespace(key=key.public_key()))
        resource = "https://example.org/mcp"
        issuer = "https://issuer.example.org"
        claims = {"iss": issuer, "aud": resource, "sub": "owner-test",
                  "iat": int(time.time())-30, "exp": int(time.time())+300}
        verify = build_jwt_auth(issuer, resource, jwks, allowed_subject="owner-test")

        def bearer(changes=None, typ="at+jwt"):
            return "Bearer " + jwt.encode({**claims, **(changes or {})}, key,
                                         algorithm="RS256", headers={"typ": typ, "kid": "synthetic"})
        self.assertEqual(verify(bearer()), "owner-test")
        for changes, typ in [({"aud": "https://other.example.org"}, "at+jwt"), ({}, "JWT"),
                             ({"iss": "https://other.example.org"}, "at+jwt"),
                             ({"aud": [resource, "extra"]}, "at+jwt"), ({"sub": "other-user"}, "at+jwt")]:
            with self.assertRaises(ApiError):
                verify(bearer(changes, typ))
