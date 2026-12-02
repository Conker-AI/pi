import hashlib
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway import store as auth_module
from gateway.api import Config, create_app
from gateway.store import AuthStore


def test_native_auth_needs_the_password_only_for_api_billing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        auth_module,
        "password_hash",
        lambda value, salt: hashlib.sha256(salt + value.encode()).hexdigest(),
    )
    password = "synthetic test owner password"
    origin = "https://localhost:8050"
    auth = AuthStore(tmp_path / "auth.db")
    auth.set_password(password)
    seen = []
    value = dict(
        available=True,
        connected=False,
        loginState="idle",
        loginId=None,
        authorizationUrl=None,
        credentialsIncluded=False,
        runtime="Claude Code",
        models=[],
    )

    def host(request):
        seen.append(request)
        return httpx.Response(200, json=value)

    app = create_app(
        Config(origin, str(auth.path), "http://pi", "r" * 32),
        store=auth,
        provider_transport=httpx.MockTransport(host),
    )
    with TestClient(app, base_url=origin) as client:
        path = "/api/host/claude"
        assert client.get(path).status_code == 401
        csrf = client.get("/auth/session").json()["csrf_token"]
        result = client.post(
            "/auth/login",
            json={"password": password},
            headers={"Origin": origin, "X-CSRF-Token": csrf},
        )
        headers = {"Origin": origin, "X-CSRF-Token": result.json()["csrf_token"]}
        assert client.get(path).json() == value
        # Signing in with the plan spends nothing per call: the session is enough.
        body = {"operation": "login", "billing": "subscription"}
        assert client.post(path, json=body).status_code == 403
        assert (
            client.post(path, json={**body, "token": "not-accepted"}, headers=headers).status_code
            == 422
        )
        assert client.get(path + "?secret=x").status_code == 422
        assert len(seen) == 1  # only the earlier read
        assert client.post(path, json=body, headers=headers).status_code == 200
        assert json.loads(seen[-1].content) == body
        assert "x-conker-verification" not in seen[-1].headers
        assert len(seen) == 2

        # Signing in with API billing spends money per call: it needs the exact one-use proof.
        body = {"operation": "login", "billing": "api"}
        assert client.post(path, json=body, headers=headers).status_code == 428
        proof = client.post(
            "/auth/verify",
            json={
                "password": password,
                "operation": {"method": "POST", "path": path, "body": body},
            },
            headers=headers,
        ).json()["verification_token"]
        checked = {**headers, "X-Conker-Verification": proof}
        assert client.post(path, json={**body, "x": 1}, headers=checked).status_code == 422
        assert len(seen) == 2
        assert client.post(path, json=body, headers=checked).status_code == 200
        assert json.loads(seen[-1].content) == body
        assert "x-conker-verification" not in seen[-1].headers
        assert client.post(path, json=body, headers=checked).status_code == 428
        assert len(seen) == 3

        login_id = "login_" + "a" * 32
        replacement_id = "login_" + "b" * 32
        body = {"operation": "cancel", "loginId": login_id}
        for invalid in (
            {"operation": "cancel"},
            {"operation": "cancel", "loginId": None},
            {**body, "billing": "subscription"},
            {**body, "loginId": "invalid"},
            {"operation": "login", "loginId": login_id},
        ):
            assert client.post(path, json=invalid, headers=headers).status_code == 422
        assert len(seen) == 3
        # Cancelling an attempt only stops something: the session is enough, no proof.
        assert client.post(path, json=body).status_code == 403
        assert client.post(path, json=body, headers=headers).status_code == 200
        assert json.loads(seen[-1].content) == body
        assert "x-conker-verification" not in seen[-1].headers
        assert len(seen) == 4
        assert (
            client.post(path, json={**body, "loginId": replacement_id}, headers=headers).status_code
            == 200
        )
        assert json.loads(seen[-1].content) == {**body, "loginId": replacement_id}
        assert len(seen) == 5


def test_current_native_claude_authorization_domain_is_preserved():
    from gateway.native_claude import request

    value = dict(
        available=True,
        connected=False,
        loginState="pending",
        loginId="login_" + "a" * 32,
        authorizationUrl="https://claude.com/cai/oauth/authorize?state=synthetic",
        credentialsIncluded=False,
        runtime="Claude Code",
        models=[],
    )
    assert request(httpx.MockTransport(lambda _: httpx.Response(200, json=value)), "GET") == value


@pytest.mark.parametrize(
    ("state", "identity"),
    [("pending", None), ("pending", "invalid"), ("canceled", "login_" + "a" * 32)],
)
def test_native_status_rejects_ambiguous_attempt_identity(state, identity):
    from gateway.native_claude import request
    from gateway.provider_control import ProviderControlError

    value = dict(
        available=True,
        connected=False,
        loginState=state,
        loginId=identity,
        authorizationUrl=None,
        credentialsIncluded=False,
        runtime="Claude Code",
        models=[],
    )
    with pytest.raises(ProviderControlError):
        request(httpx.MockTransport(lambda _: httpx.Response(200, json=value)), "GET")
    assert request(None, "GET")["loginId"] is None


# Settings on a server (no SSH): the host helper runs the sign-in (conker scripts/claude_signin.py).
STATE = "s" * 43
LINK = (
    "https://claude.com/cai/oauth/authorize?code=true&response_type=code"
    "&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback"
    f"&code_challenge=synthetic&code_challenge_method=S256&state={STATE}"
)
CODE = "synthetic-authorization-code#" + STATE
LOGIN = "login_" + "a" * 32


def helper_status(**changes):
    return (
        dict(
            available=True,
            connected=False,
            loginState="pending",
            loginId=LOGIN,
            authorizationUrl=LINK,
            credentialsIncluded=False,
            runtime="Claude Code",
            models=[],
            codeEntry=True,
            problem=None,
        )
        | changes
    )


def signed_in(tmp_path, monkeypatch, host, *, socket="/private/control.sock", transport=True):
    monkeypatch.setattr(
        auth_module,
        "password_hash",
        lambda value, salt: hashlib.sha256(salt + value.encode()).hexdigest(),
    )
    origin = "https://localhost:8050"
    auth = AuthStore(tmp_path / "auth.db")
    auth.set_password("synthetic test owner password")
    app = create_app(
        Config(origin, str(auth.path), "http://pi", "r" * 32, provider_control_socket=socket),
        store=auth,
        provider_transport=httpx.MockTransport(host) if transport else None,
    )
    client = TestClient(app, base_url=origin)
    client.__enter__()
    csrf = client.get("/auth/session").json()["csrf_token"]
    result = client.post(
        "/auth/login",
        json={"password": "synthetic test owner password"},
        headers={"Origin": origin, "X-CSRF-Token": csrf},
    )
    return client, {"Origin": origin, "X-CSRF-Token": result.json()["csrf_token"]}


def test_server_sign_in_sends_the_pasted_code_to_the_helper_once(tmp_path, monkeypatch):
    seen, answer = [], [helper_status()]

    def host(request):
        seen.append(request)
        assert request.url.path == "/claude" and "cookie" not in request.headers
        return httpx.Response(200, json=answer[0])

    client, headers = signed_in(tmp_path, monkeypatch, host)
    path = "/api/host/claude"
    with client:
        assert client.get(path).json() == helper_status()
        body = {"operation": "code", "loginId": LOGIN, "code": CODE}
        assert client.post(path, json=body).status_code == 403  # no CSRF: never sent
        for invalid in (
            {"operation": "code", "loginId": LOGIN},
            {"operation": "code", "code": CODE},
            {**body, "billing": "subscription"},
            {**body, "code": CODE.replace("#", "")},
            {**body, "code": " " + CODE},
            {**body, "code": CODE + "#" + STATE},
            {**body, "code": "c" * 513 + "#" + STATE},
            {**body, "code": 7},
        ):
            refused = client.post(path, json=invalid, headers=headers)
            assert refused.status_code == 422
            assert "synthetic-authorization-code" not in refused.text
        assert len(seen) == 1
        answer[0] = helper_status(
            loginState="complete",
            loginId=None,
            authorizationUrl=None,
            codeEntry=False,
            connected=True,
            models=["sonnet"],
        )
        # Pasting the plan's code is part of signing in with the plan: the session is enough.
        done = client.post(path, json=body, headers=headers)
        assert done.status_code == 200 and done.json()["connected"] is True
        assert json.loads(seen[-1].content) == body
        assert "x-conker-verification" not in seen[-1].headers
        assert len(seen) == 2


def test_server_route_uses_the_helper_socket(tmp_path, monkeypatch):
    from gateway import native_claude

    sockets = []

    def transport(*, uds):
        sockets.append(uds)
        return httpx.MockTransport(lambda _request: httpx.Response(200, json=helper_status()))

    monkeypatch.setattr(native_claude.httpx, "HTTPTransport", transport)
    # A server has no workspace bridge: the route asks the host helper on its private socket.
    client, _headers = signed_in(tmp_path, monkeypatch, None, transport=False)
    with client:
        assert client.get("/api/host/claude").json() == helper_status()
    assert sockets == ["/private/control.sock"]
    # No socket and no workspace bridge: nothing to ask.
    assert native_claude.request(None, "GET")["available"] is False


def test_a_helper_from_before_settings_sign_in_reads_as_unavailable():
    from gateway import native_claude
    from gateway.provider_control import ProviderControlError

    old = httpx.MockTransport(
        lambda _request: httpx.Response(404, json={"error": "unsupported_operation"})
    )
    value = native_claude.request(old, "GET", socket="/private/control.sock")
    assert value["available"] is False and "codeEntry" not in value
    with pytest.raises(ProviderControlError):
        native_claude.request(old, "POST", {"operation": "login"}, socket="/private/c.sock")


@pytest.mark.parametrize(
    ("code", "status"),
    [("code_used", 409), ("sign_in_running", 409), ("no_sign_in", 409), ("other", 409)],
)
def test_helper_refusals_become_fixed_messages(tmp_path, monkeypatch, code, status):
    def host(_request):
        return httpx.Response(409, json={"error": code, "echo": CODE})

    client, headers = signed_in(tmp_path, monkeypatch, host)
    with client:
        body = {"operation": "code", "loginId": LOGIN, "code": CODE}
        refused = client.post("/api/host/claude", json=body, headers=headers)
    assert refused.status_code == status
    assert STATE not in refused.text and "synthetic-authorization" not in refused.text


@pytest.mark.parametrize(
    "changes",
    [
        {"codeEntry": True, "loginState": "idle", "loginId": None},
        {"codeEntry": True, "authorizationUrl": None},
        {"problem": "anything else"},
        {"code": CODE},
    ],
)
def test_helper_status_must_be_coherent(changes):
    from gateway.native_claude import request
    from gateway.provider_control import ProviderControlError

    bad = httpx.MockTransport(lambda _request: httpx.Response(200, json=helper_status(**changes)))
    with pytest.raises(ProviderControlError):
        request(bad, "GET", socket="/private/control.sock")
