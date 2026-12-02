"""Owner host controls: provider credentials, ChatGPT and Claude sign-in, native Claude and Codex sessions."""

from __future__ import annotations

import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .operations import json_body
from .store import AuthError


def router(app, session, admit_write):
    routes = APIRouter()

    @routes.get("/api/host/providers")
    @routes.post("/api/host/providers")
    async def host_providers(request: Request):
        from starlette.concurrency import run_in_threadpool

        from . import provider_control

        session(request)
        if request.scope["query_string"]:
            raise AuthError("Provider control does not accept query parameters.", 422)
        body = None
        if request.method == "POST":
            try:
                body = provider_control.validate_operation(
                    await json_body(request, max_bytes=16384)
                )
            except provider_control.ProviderControlError:
                raise AuthError("Invalid provider operation.", 422) from None
            # Entering a key and the paid-model policy need the password; checking, switching to,
            # recovering or discarding a key he already entered needs the session.
            admit_write(
                request,
                body,
                password=body["operation"] in {"stage", "paid-policy", "recover-paid-policy"},
            )
        try:
            value = await run_in_threadpool(
                provider_control.request,
                app.state.config.provider_control_socket,
                request.method,
                body,
                transport=app.state.provider_transport
                if app.state.config.provider_control_socket
                else None,
            )
        except provider_control.ProviderControlError as error:
            raise AuthError(str(error), 503) from None
        return JSONResponse(value)

    @routes.get("/api/host/chatgpt")
    @routes.post("/api/host/chatgpt")
    async def host_chatgpt(request: Request):
        from starlette.concurrency import run_in_threadpool

        from . import chatgpt
        from .provider_control import ProviderControlError

        session(request)
        if request.scope["query_string"]:
            raise AuthError("Subscription control does not accept query parameters.", 422)
        body = None
        if request.method == "POST":
            try:
                body = chatgpt.validate_operation(await json_body(request, max_bytes=1024))
            except ProviderControlError:
                raise AuthError("Invalid subscription operation.", 422) from None
            # Signing in to his own plan, or out of it, is undone by doing the other.
            admit_write(request, body, password=False)
        try:
            value = await run_in_threadpool(
                chatgpt.request,
                app.state.config.provider_control_socket,
                request.method,
                body,
                transport=app.state.provider_transport,
            )
        except ProviderControlError as error:
            raise AuthError(str(error), 503) from None
        return JSONResponse(value)

    @routes.get("/api/host/claude")
    @routes.post("/api/host/claude")
    async def host_claude(request: Request):
        from starlette.concurrency import run_in_threadpool

        from . import native_claude
        from .provider_control import ProviderControlError

        session(request)
        if request.scope["query_string"]:
            raise AuthError("Native control does not accept query parameters.", 422)
        body = None
        if request.method == "POST":
            try:
                body = native_claude.Operation.model_validate(
                    await json_body(request, max_bytes=1024)
                ).model_dump(exclude_none=True)
                if body["operation"] != "login" and "billing" in body:
                    raise ValueError()
            except ValueError:
                raise AuthError("Invalid native authentication operation.", 422) from None
            # Signing in with API billing spends money per call; with the plan it doesn't, and
            # pasting the plan's code or cancelling is part of that sign-in: the session is enough.
            admit_write(request, body, password=body.get("billing") == "api")
        try:
            return JSONResponse(
                await run_in_threadpool(
                    lambda: native_claude.request(
                        app.state.provider_transport,
                        request.method,
                        body,
                        socket=app.state.config.provider_control_socket,
                    )
                )
            )
        except ProviderControlError as exc:
            raise AuthError(str(exc), getattr(exc, "status", 503)) from None

    async def native_session_request(request: Request, action: str, identity: str | None = None):
        from starlette.concurrency import run_in_threadpool

        from . import native_sessions

        session(request)
        if request.scope["query_string"] or (
            identity is not None and not re.fullmatch(native_sessions.SESSION_ID, identity)
        ):
            raise AuthError(
                "Invalid native session request.", 422, code="invalid_native_session_request"
            )
        body = None
        if action == "stop":
            try:
                body = native_sessions.Stop.model_validate(
                    await json_body(request, max_bytes=1024)
                ).model_dump()
            except ValueError:
                raise AuthError(
                    "Invalid native session stop operation.",
                    422,
                    code="invalid_native_session_request",
                ) from None
            admit_write(request, body, password=False)
        try:
            result = await run_in_threadpool(
                native_sessions.request, app.state.provider_transport, action, identity, body
            )
        except native_sessions.NativeSessionsError as exc:
            raise AuthError(str(exc), exc.status, code=exc.code) from None
        return JSONResponse(result)

    @routes.get("/api/host/claude/sessions")
    async def native_session_list(request: Request):
        return await native_session_request(request, "list")

    @routes.get("/api/host/claude/sessions/{identity}")
    async def native_session_status(identity: str, request: Request):
        return await native_session_request(request, "status", identity)

    @routes.get("/api/host/claude/sessions/{identity}/output")
    async def native_session_output(identity: str, request: Request):
        return await native_session_request(request, "output", identity)

    @routes.post("/api/host/claude/sessions/{identity}/stop")
    async def native_session_stop(identity: str, request: Request):
        return await native_session_request(request, "stop", identity)

    async def codex_session_request(request: Request, action: str, identity: str | None = None):
        from starlette.concurrency import run_in_threadpool

        from . import codex_sessions
        from .native_sessions import NativeSessionsError

        session(request)
        try:
            result = await run_in_threadpool(
                codex_sessions.request,
                app.state.provider_transport,
                action,
                identity,
                request.scope["query_string"],
            )
        except NativeSessionsError as exc:
            raise AuthError(str(exc), exc.status, code=exc.code) from None
        return JSONResponse(result)

    @routes.get("/api/host/codex/sessions")
    async def codex_session_list(request: Request):
        return await codex_session_request(request, "list")

    @routes.get("/api/host/codex/sessions/{identity}")
    async def codex_session_status(identity: str, request: Request):
        return await codex_session_request(request, "status", identity)

    @routes.get("/api/host/ops")
    @routes.get("/api/host/ops/{identity}")
    @routes.post("/api/host/ops")
    @routes.post("/api/host/read")
    async def host_operations(request: Request, identity: str | None = None):
        """Server actions (ADR-0014): the receipts, three reads (services.status, backup.list,
        update.check) and the actions: backup.verify, services.restart and backup.run with his
        session (none of them deletes or replaces anything), update.run with his password too.
        Answers are the helper's own."""
        from starlette.concurrency import run_in_threadpool

        from . import host_ops

        session(request)
        try:
            if request.scope["query_string"] or (
                identity is not None and not re.fullmatch(host_ops.OP_ID, identity)
            ):
                raise host_ops.invalid(
                    "Name one server action by its id, without query parameters."
                )
            body, path = None, "/host/ops" if identity is None else f"/host/ops/{identity}"
            if request.method == "POST":
                read = request.url.path == "/api/host/read"
                path = "/host/read" if read else "/host/ops"
                body = host_ops.validate(await json_body(request, max_bytes=1024), read=read)
                if not read:
                    # An update replaces every service, so it asks for the password again.
                    admit_write(
                        request,
                        body,
                        password=body["operation"] in host_ops.PASSWORD_ACTIONS,
                    )
            status, value = await run_in_threadpool(
                host_ops.request,
                app.state.provider_transport,
                app.state.config.provider_control_socket,
                request.method,
                path,
                body,
            )
        except host_ops.HostOpsError as error:
            status, value = error.status, {"error": error.code, "message": str(error)}
        return JSONResponse(value, status_code=status)

    return routes
