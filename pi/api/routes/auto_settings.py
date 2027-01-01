from fastapi import APIRouter, Depends

from pi.context import research
from pi.conversation import recent
from pi.conversation import settings as session_settings
from pi.models import auto_settings


def router(state, authorize):
    routes = APIRouter(dependencies=[Depends(authorize)])

    def web_ready(session_id):
        execution = session_settings.execution(state().store, session_id) if session_id else None
        return research.WEB_TOOL in {tool.id for tool in state().loop._available_tools(execution)}

    @routes.post("/models/auto-settings")
    def propose(body: auto_settings.Request):
        """Proposed settings for the next message; saves and grants nothing."""
        return auto_settings.propose(
            state().store,
            state().router.adapters(),
            body,
            source_privacy=session_settings.source_privacy,
            recent=lambda sid: recent.messages(state().store, sid),
            web_ready=web_ready,
        )

    return routes
