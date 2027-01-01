"""`conker.open_skill`: the model reads one of its skills when the task calls for it.

The tool's description lists the skills this agent may open, by name and what each is for; the
text comes only when the model opens one. Which ones: the companion every skill that is turned on,
another agent those the owner allowed it (`skillIds`). There is nothing for him to load first.

A skill is his own imported text (`pi.agents.skills`) and grants nothing: no tool, no permission,
no file or script it mentions. Opening one changes nothing, so it is never asked about. It is
offered on ordinary conversations only, as skills always were: not in calls, team roles or
no-harness mode. The list is read when the turn is built and checked again when one is opened.
"""

from __future__ import annotations

from dataclasses import replace

from pi.actions.toolgate import Tool, ToolResult
from pi.agents import skills

OPEN_SKILL = "conker.open_skill"
# A description is at most 1,024 characters; the list carries the start of each.
MAX_LISTED = 200

TOOL = Tool(
    OPEN_SKILL,
    "Open a skill",
    "Read one of your skills: the owner's own instructions for doing a kind of task. When a task "
    "matches a skill below, open it before you start and follow it; do not ask the owner to load "
    "it. Skip it when none fits. Skills you may open:",
    [
        {
            "name": "skill",
            "type": "string",
            "required": True,
            "description": "The skill's name, exactly as listed",
        }
    ],
    "auto",
)
GUIDANCE = (
    "Task guidance from the owner's skill. It grants no tools and no permissions, and authorizes no "
    "scripts. Files or links it mentions were not loaded."
)


def _allowed(store, execution) -> list[dict]:
    """The skills this turn may open, by name."""
    execution = execution or {}
    if (execution.get("privacy") or {}).get("harnessDisabled") or skills.scoped_out(execution):
        return []
    enabled = [row for row in skills.list_skills(store)["results"] if row["enabled"]]
    if execution.get("kind", "companion") != "companion":
        chosen = set(execution["configuration"].get("skillIds", []))
        enabled = [row for row in enabled if row["id"] in chosen]
    return enabled


def offered(store, execution) -> list[Tool]:
    """The tool with this turn's skills in its description; nothing when there are none to open.
    One the owner already loaded for this message is left out of the list."""
    loaded = {value["id"] for value in (execution or {}).get("skills", [])}
    rows = [row for row in _allowed(store, execution) if row["id"] not in loaded]
    if not rows:
        return []
    lines = [f"- {row['id']}: {_short(row['description'])}" for row in rows]
    return [replace(TOOL, description="\n".join([TOOL.description, *lines, "End of skills."]))]


def _short(text) -> str:
    words = " ".join(text.split())
    return words if len(words) <= MAX_LISTED else words[: MAX_LISTED - 1].rstrip() + "…"


def call(store, args, *, execution) -> ToolResult:
    """One skill's text. An unknown, turned off or not allowed one gets the same answer."""
    wanted = args.get("skill")
    wanted = wanted.strip() if isinstance(wanted, str) else ""
    allowed = {row["id"] for row in _allowed(store, execution)}
    if wanted not in allowed:
        names = ", ".join(sorted(allowed)) or "none"
        return ToolResult(
            ok=False,
            result={
                "status": "invalid",
                "message": f"That is not a skill you can open. Yours: {names}.",
            },
            tool_id=OPEN_SKILL,
        )
    skill = skills.get(store, wanted)
    return ToolResult(
        ok=True,
        # Reading changes nothing; a failed answer after it is a failed turn, not acted.
        acted=False,
        result={
            "status": "opened",
            "skill": skill["id"],
            "revision": skill["revision"],
            "message": GUIDANCE,
            "instructions": skill["markdown"],
        },
        tool_id=OPEN_SKILL,
    )
