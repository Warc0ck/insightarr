"""Small OIDC Authorization Code client for HTTPS, same-origin issuer endpoints.

The provider's discovery document defines the actual endpoints. Neither cookies
nor client credentials may cross an origin or follow a redirect.
"""
import asyncio
import base64
import hashlib
import json
import re
import ssl
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import store

CALLBACK = "/api/auth/oidc/callback"
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"
BAD_TOKEN = "Provider identity could not be verified. Check signing keys, issuer, audience and clock."
NETWORK = "Unable to reach the identity provider. Check the URL, trusted HTTPS certificate and network."
BAD_DISCOVERY = "OpenID configuration was not found or is unsupported. Check the issuer and application slug."
ALGORITHMS = ("RS256", "ES256")


def require(ok, message=BAD_TOKEN, status=400):
    if not ok:
        raise HTTPException(status, message)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Grant(Model):
    role: Literal["Viewer", "Operator", "Custom", "Administrator"] = "Viewer"
    services: list[int] | None = Field(default_factory=list, max_length=256)


class Mapping(Grant):
    group: str = Field(min_length=1, max_length=150)


class Config(Model):
    provider: Literal["Authentik", "OpenID Connect"]
    base: str = Field(max_length=512)
    issuer: str = Field(max_length=1024)
    client: str = Field(min_length=1, max_length=512)
    secret: str = Field(default="", max_length=4096, repr=False)
    creation: Literal["Approval", "Automatic", "Linked only"] = "Approval"
    access: Grant = Field(default_factory=Grant)
    mappings: list[Mapping] = Field(default_factory=list, max_length=100)
    primary: bool = False
    allowAdmin: bool = False

    def validate_connection(self):
        origin(self.issuer)
        require(origin(self.base) == self.base, "Use the HTTPS root address of Insightarr.")
        require(self.client.strip() == self.client and ":" not in self.client and self.secret.strip(),
                "Enter the Client ID and Client Secret.")

    def validate_settings(self, services):
        self.validate_connection()
        require(self.access.role != "Administrator", "Administrator cannot be a default role.")
        groups = [m.group for m in self.mappings]
        require(len(set(groups)) == len(groups) and all(g.strip() == g for g in groups),
                "Use unique group names without surrounding whitespace.")
        for grant in self.mappings or [self.access]:
            if grant.role == "Administrator":
                require(self.allowAdmin and grant.services is None,
                        "Confirm administrator mapping and allow all services.")
            if grant.services is not None:
                require(set(grant.services) <= services, "Remove unavailable services before saving.", 409)

    def grant(self, claims):
        if not self.mappings:
            return self.access
        groups = claims.get("groups")
        if isinstance(groups, list) and all(isinstance(s, str) for s in groups):
            matches = [rule for rule in self.mappings if rule.group in groups]
            if len(matches) == 1:
                return matches[0]
        raise HTTPException(403, "Exactly one configured access group must match. Contact your administrator.")


def origin(url):
    try:
        # Keep browser, Python and HTTP client URL interpretations identical.
        parts = urlsplit(url)
        if (url.startswith("https://") and parts.hostname and parts.port != 0
                and re.fullmatch(r"https://[A-Za-z0-9.\[\]:_-]+(?:/[A-Za-z0-9._~/-]*)?", url)
                and not {"..","."}.intersection(parts.path.split("/"))):
            return "https://" + parts.netloc
    except (ValueError, TypeError):
        pass
    raise HTTPException(400, "Use an absolute HTTPS URL without credentials, query or fragment.")


async def fetch(url, *, error=BAD_DISCOVERY, **options):
    try:
        async with asyncio.timeout(10), httpx.AsyncClient(
                timeout=6, follow_redirects=False, trust_env=False, verify=ssl.create_default_context()) as client:
            async with client.stream("POST" if "data" in options else "GET", url,
                                     headers={"Accept":"application/json","Accept-Encoding":"identity"},
                                     **options) as response:
                require(response.status_code == 200 and
                        response.headers.get("content-encoding","identity") == "identity", error)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    require(len(body) <= 262144, error)
                data = json.loads(body)
                require(isinstance(data, dict), error)
                return data
    except (httpx.HTTPError, TimeoutError, OSError):
        raise HTTPException(400, NETWORK) from None
    except (ValueError, RecursionError, UnicodeError):
        raise HTTPException(400, error) from None


@dataclass
class Provider:
    authorize: str
    token: str
    keys: list
    basic: bool
    userinfo: str | None


async def discover(config):
    root = origin(config.issuer)
    data = await fetch(config.issuer.rstrip("/") + "/.well-known/openid-configuration")
    require(data.get("issuer") == config.issuer, "Issuer mismatch. Check the exact Issuer URL, including its final slash.")
    for field in ("authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint"):
        if field == "userinfo_endpoint" and field not in data:
            continue
        endpoint = data.get(field)
        require(isinstance(endpoint, str) and origin(endpoint) == root,
                "All provider endpoints must use the issuer's HTTPS origin.")
    for field, expected in (("response_types_supported", "code"), ("code_challenge_methods_supported", "S256"),
                            ("grant_types_supported", "authorization_code")):
        values = data.get(field, [expected])
        require(isinstance(values, list) and expected in values, "Enable Authorization Code with PKCE S256.")
    methods = data.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
    require(isinstance(methods, list) and ("client_secret_basic" in methods or "client_secret_post" in methods),
            "Use a confidential client with a client secret.")
    keys = (await fetch(data["jwks_uri"], error="Could not fetch the provider signing keys.")).get("keys")
    require(isinstance(keys, list) and any(
        isinstance(key, dict) and key.get("kty") in ("RSA","EC") and key.get("use","sig") == "sig"
        for key in keys), "Select an RSA or EC signing key in your provider.")
    return Provider(data["authorization_endpoint"], data["token_endpoint"], keys,
                    "client_secret_basic" in methods, data.get("userinfo_endpoint"))


def b64digest(text):
    return base64.urlsafe_b64encode(hashlib.sha256(text.encode("ascii")).digest()).decode().rstrip("=")


def authorization(config, provider, state, nonce, verifier, link=False):
    data = dict(response_type="code", scope="openid profile", client_id=config.client,
                redirect_uri=config.base + CALLBACK, state=state, nonce=nonce,
                code_challenge=b64digest(verifier), code_challenge_method="S256")
    if link:
        data["prompt"] = "login"
    return provider.authorize + "?" + urlencode(data)


def decode(config, keys, token, *, logout=False):
    require(isinstance(token, str) and len(token) <= 65536)
    try:
        header = jwt.get_unverified_header(token)
        alg = header["alg"]
        require(alg in ALGORITHMS and not header.get("crit"))
        matching = [key for key in keys if isinstance(key,dict)
                    and ("kid" not in header or key.get("kid") == header["kid"])
                    and key.get("use","sig") == "sig" and key.get("alg",alg) == alg
                    and key.get("kty") == ("RSA" if alg == "RS256" else "EC")]
        require(len(matching) == 1)
        key = jwt.PyJWK.from_dict(matching[0], algorithm=alg)
        required = ["iss","aud","iat"] + (["jti","events"] if logout else ["sub","exp","nonce"])
        claims = jwt.decode(token, key.key, algorithms=[alg], audience=config.client, issuer=config.issuer,
                            options={"require":required}, leeway=15)
        require(type(claims["iat"]) is int and abs(store.now()-claims["iat"]) <= 300)
        aud = claims["aud"]
        if "azp" in claims or (not logout and isinstance(aud, list) and len(aud)>1):
            require(claims.get("azp") == config.client)
        for field in ("sid","sub","jti"):
            if field in claims:
                require(isinstance(claims[field],str) and 0 < len(claims[field]) <= 1024)
        if logout:
            require("nonce" not in claims and claims["events"] == {LOGOUT_EVENT:{}}
                    and ("sub" in claims or "sid" in claims))
        else:
            require("events" not in claims and type(claims["exp"]) is int)
        return claims
    except Exception:
        # Never pass provider-controlled input through error or log messages.
        raise HTTPException(400, BAD_TOKEN) from None


async def exchange(config, provider, code, verifier, nonce):
    body = dict(grant_type="authorization_code", code=code, code_verifier=verifier,
                redirect_uri=config.base + CALLBACK, client_id=config.client)
    auth = None
    if provider.basic:
        auth = (config.client, config.secret)
    else:
        body["client_secret"] = config.secret
    data = await fetch(provider.token, data=body, auth=auth,
                       error="Code exchange failed. Check Client ID, Client Secret and the exact Redirect URI.")
    claims = decode(config, provider.keys, data.get("id_token"))
    require(isinstance(claims["nonce"],str) and claims["nonce"] == nonce)
    if provider.userinfo and ("preferred_username" not in claims or (config.mappings and "groups" not in claims)):
        token = data.get("access_token")
        require(isinstance(token,str) and re.fullmatch(r"[a-zA-Z0-9~+./_=-]{1,65536}",token))
        profile = await fetch(provider.userinfo, auth=httpx_auth(token), error="Could not verify the provider profile.")
        require(profile.get("sub") == claims["sub"])
        for name in ("groups","preferred_username","name"):
            if name in profile:
                claims[name] = profile[name]
    return claims


def httpx_auth(token):
    def authorize(request):
        request.headers["Authorization"] = "Bearer " + token
        return request
    return authorize
