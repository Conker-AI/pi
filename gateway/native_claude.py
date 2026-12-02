"""Owner-authenticated control for the unmodified Claude Code process.

Two hosts answer it. The Windows workspace runs Claude Code beside a browser, so its sign-in
returns through the browser by itself. A server has no browser: its host helper (conker
scripts/claude_signin.py, on the private provider-control socket) runs Claude Code's sign-in in
the subscription runtime, and the owner pastes the code the sign-in page shows (`code`). That
code is the only thing besides the link that crosses here; the credentials stay with Claude Code.
"""

from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, model_validator

from .provider_control import ProviderControlError, Strict

# "code#state": printable ASCII without spaces, one "#" (conker scripts/claude_link.py CODE).
CODE = r"^[\x21\x22\x24-\x7e]{1,512}#[\x21\x22\x24-\x7e]{16,128}$"
Problem = Literal[
    "runtime_unavailable",
    "server_busy",
    "no_sign_in_link",
    "code_mismatch",
    "code_rejected",
    "sign_in_failed",
]
# The host helper's refusals, as fixed words: its answer is never passed on.
REFUSALS = {
    "sign_in_running": "A Claude Code sign-in is already running. Finish or cancel it first.",
    "no_sign_in": "That sign-in is no longer waiting for a code. Refresh to see where it is.",
    "code_used": "This sign-in already has its code. Wait for it to finish, or cancel it.",
}


class Operation(Strict):
    operation: Literal["login", "cancel", "logout", "code"]
    billing: Literal["subscription", "api"] | None = None
    loginId: str | None = Field(default=None, pattern=r"^login_[0-9a-f]{32}$")
    code: str | None = Field(default=None, max_length=641, pattern=CODE)

    @model_validator(mode="after")
    def exact_operation(self):
        fields = self.model_fields_set
        if self.operation == "cancel":
            if fields != {"operation", "loginId"} or self.loginId is None:
                raise ValueError("Cancellation requires the exact sign-in identity.")
        elif self.operation == "code":
            if fields != {"operation", "loginId", "code"} or None in (self.loginId, self.code):
                raise ValueError("A code needs the exact sign-in identity.")
        elif self.operation == "login":
            if not fields <= {"operation", "billing"}:
                raise ValueError("Invalid native authentication operation.")
        elif fields != {"operation"}:
            raise ValueError("Invalid native authentication operation.")
        return self


class Status(Strict):
    available: bool
    connected: bool
    loginState: Literal["idle", "pending", "complete", "failed", "expired", "canceled"]
    loginId: str | None = Field(pattern=r"^login_[0-9a-f]{32}$")
    authorizationUrl: str | None = Field(max_length=4096)
    credentialsIncluded: Literal[False]
    runtime: Literal["Claude Code"]
    models: list[str] = Field(max_length=100)
    # A server's host helper only: whether the sign-in waits for the pasted code now, and why
    # the last one did not finish. Absent (None) where the browser returns the sign-in itself.
    codeEntry: bool | None = None
    problem: Problem | None = None

    @model_validator(mode="after")
    def pending_identity(self):
        if (self.loginState == "pending") != (self.loginId is not None):
            raise ValueError("Native sign-in status has no matching identity.")
        if self.codeEntry and (self.loginState != "pending" or not self.authorizationUrl):
            raise ValueError("A code is asked for only with a sign-in link.")
        return self


class Refused(ProviderControlError):
    status = 409


UNAVAILABLE = dict(
    available=False,
    connected=False,
    loginState="idle",
    loginId=None,
    authorizationUrl=None,
    credentialsIncluded=False,
    runtime="Claude Code",
    models=[],
)


def request(transport, method, body=None, *, socket=""):
    """The workspace bridge (`transport`) or a server's host helper (`socket`)."""
    if transport is None and not socket:
        return dict(UNAVAILABLE)
    try:
        with httpx.Client(
            transport=transport or httpx.HTTPTransport(uds=socket),
            timeout=45,  # the helper waits up to 20 s for Claude Code's link or its code check
            trust_env=False,
            follow_redirects=False,
        ) as client:
            response = client.request(method, "http://conker-host/claude", json=body)
            if socket and response.status_code == 404 and method == "GET":
                return dict(UNAVAILABLE)  # a host helper from before Settings could sign in
            if socket and response.status_code == 409 and len(response.content) <= 4096:
                answer = response.json()
                code = answer.get("error") if isinstance(answer, dict) else None
                raise Refused(
                    REFUSALS[code]
                    if isinstance(code, str) and code in REFUSALS
                    else "Claude Code sign-in refused this. Refresh and try again."
                )
            response.raise_for_status()
            if len(response.content) > 65536:
                raise ValueError()
            result = Status.model_validate_json(response.content)
            if result.authorizationUrl:
                url = urlsplit(result.authorizationUrl)
                if (
                    url.scheme != "https"
                    or url.hostname
                    not in {
                        "claude.ai",
                        "claude.com",
                        "console.anthropic.com",
                        "platform.claude.com",
                    }
                    or url.username
                    or url.password
                ):
                    raise ValueError()
            # Only the fields the host sent: the workspace bridge sends neither codeEntry nor problem.
            return result.model_dump(exclude_unset=True)
    except ProviderControlError:
        raise  # already fixed words (a ValueError too)
    except (httpx.HTTPError, ValueError):
        raise ProviderControlError(
            "Native Claude Code status is unavailable. Refresh before retrying."
        ) from None
