"""An agent sees the skills it may use and opens the one a task needs; a skill grants no tool."""

import json
from contextlib import closing

import pytest
from test_loop import Recorder, loop_with
from test_skills import imported
from test_tool_turns import CALL, FakeGate, build

from pi.actions.toolgate import Tool
from pi.agents import profiles as agents
from pi.agents import skills
from pi.conversation import settings as session_settings
from pi.conversation import submissions
from pi.conversation.store import Store
from pi.turns import access, native_tools, open_skill, queue
from pi.turns.failures import TurnFailed


@pytest.fixture
def store(tmp_path):
    with closing(Store(tmp_path / "agent-skills.db")) as value:
        yield value


def configuration(skill_ids=(), name="Reviewer"):
    return agents.AgentInput(
        name=name,
        role="Review work",
        instructions="Review what the owner gives you.",
        modelId=None,
        toolIds=[],
        memory=agents.MemorySelection(scope="conversation", memoryIds=[]),
        skillIds=list(skill_ids),
    )


def chat_with(store, agent, harness_disabled=False):
    sid = store.create_session()
    session_settings.save(
        store,
        sid,
        session_settings.Update(
            expected_revision=0,
            settings=session_settings.Settings(
                agentId=agent["id"],
                privacy=session_settings.Privacy(
                    memoryDisabled=False, harnessDisabled=harness_disabled
                ),
            ),
        ),
    )
    return sid


def listed(store, sid=None, execution=None):
    """The description of the offered tool, or None when it is not offered."""
    execution = execution or session_settings.execution(store, sid)
    tools = open_skill.offered(store, execution)
    return tools[0].description if tools else None


def opened(store, sid, skill):
    execution = session_settings.execution(store, sid)
    return open_skill.call(store, {"skill": skill}, execution=execution)


def test_the_model_sees_the_list_opens_one_and_answers_with_its_text(store):
    imported(store, body="Use the agent checklist.")
    agent = agents.create(store, configuration(["review"]))
    request = json.dumps({"tool": open_skill.OPEN_SKILL, "args": {"skill": "review"}})
    loop, provider = build(store, [request, "Done."], FakeGate())
    sid = chat_with(store, agent)
    result = loop.run_turn(sid, "Look at this", request_id="agent_skill_turn")
    assert result["message"]["content"] == "Done."
    first, second = ("\n".join(message.content for message in call) for call in provider.sent[:2])
    assert "- review: Review supplied evidence" in first
    assert "Use the agent checklist." not in first
    assert "Use the agent checklist." in second
    # Reading a skill is not an action in the world, and nothing is listed as done on its own.
    assert not store.get_turn(result["turn_id"])["acted"]
    with store._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM handled_actions").fetchone()[0] == 0


def test_an_agent_opens_only_the_skills_allowed_to_it_and_the_companion_any(store):
    imported(store, "review", "Agent checklist.")
    imported(store, "tone", "Be brief.")
    mine = chat_with(store, agents.create(store, configuration(["review"])))
    bare = chat_with(store, agents.create(store, configuration(name="Bare")))
    companion = store.create_session()
    assert "- review:" in listed(store, mine) and "- tone:" not in listed(store, mine)
    assert listed(store, bare) is None
    assert "- review:" in listed(store, companion) and "- tone:" in listed(store, companion)
    assert opened(store, mine, "review").ok
    refused = opened(store, mine, "tone")
    assert not refused.ok and "Be brief." not in json.dumps(refused.result)
    assert not opened(store, bare, "review").ok
    assert opened(store, companion, "tone").ok


def test_opening_a_skill_never_asks_even_in_ask_me_or_after_outside_content(store):
    imported(store)
    loop, provider = build(store, [], FakeGate())
    sid = store.create_session()
    execution = session_settings.execution(store, sid)
    execution["settings"]["access"] = "ask"
    [tool] = open_skill.offered(store, execution)
    decided = access.decide(
        loop,
        tool,
        {"skill": "review"},
        execution={**execution, "projectContext": [{"outside": True}]},
        session_id=sid,
        turn_id=None,
        native=native_tools.owns,
        delegate=lambda: False,
    )
    assert decided[0] == "run" and provider.sent == []


def test_a_skill_loaded_for_the_message_is_not_listed_again(store):
    imported(store)
    imported(store, "tone", "Be brief.")
    sid = store.create_session()
    submissions.reserve(store, "picked_for_message", sid, "Look", {}, skill_ids=["tone"])
    bound = submissions.bind(store, "picked_for_message")
    execution = session_settings.execution(store, sid, turn_id=bound["turn_id"])
    text = listed(store, execution=execution)
    assert "- review:" in text and "- tone:" not in text


def test_a_skill_grants_no_tool(store):
    imported(store)
    agent = agents.create(store, configuration(["review"]))
    loop = loop_with(store, Recorder())

    class Gate:
        def tools(self):
            return [Tool("read", "Read", "Existing permitted read", [])]

    loop.toolgate = Gate()
    before = [tool.id for tool in loop._available_tools()]
    sid = chat_with(store, agent)
    result = loop.run_turn(sid, "Look at this", request_id="agent_skill_tools")
    execution = session_settings.execution(store, sid, turn_id=result["turn_id"])
    assert execution["configuration"]["toolIds"] == []
    assert execution["authority"] == "none"
    assert [tool.id for tool in loop._available_tools()] == before


def test_no_harness_calls_and_team_roles_open_none(store):
    imported(store)
    agent = agents.create(store, configuration(["review"]))
    sid = chat_with(store, agent, harness_disabled=True)
    assert listed(store, sid) is None
    assert not opened(store, sid, "review").ok
    plain = session_settings.execution(store, chat_with(store, agent))
    assert listed(store, execution=plain)
    assert listed(store, execution={**plain, "callExecution": {"id": "call_1"}}) is None
    assert listed(store, execution={**plain, "kind": "team-role"}) is None


def test_a_skill_turned_off_is_neither_listed_nor_opened(store):
    imported(store)
    imported(store, "tone", "Be brief.")
    agent = agents.create(store, configuration(["review", "tone"]))
    skills.set_state(store, "review", skills.State(expected_revision=1, enabled=False))
    sid = chat_with(store, agent)
    assert "- review:" not in listed(store, sid) and "- tone:" in listed(store, sid)
    assert not opened(store, sid, "review").ok


def test_agent_skill_ids_are_checked_when_saved(store):
    imported(store)
    with pytest.raises(ValueError):
        configuration(["review"] * 2)
    with pytest.raises(ValueError):
        configuration([f"skill-{number}" for number in range(21)])
    with pytest.raises(ValueError):
        configuration(["Bad/Name"])
    with pytest.raises(agents.AgentError) as error:
        agents.create(store, configuration(["missing"]))
    assert error.value.detail["code"] == "unknown_skill"
    agent = agents.create(store, configuration(["review"], name="Other"))
    with pytest.raises(agents.AgentError) as error:
        agents.update(
            store,
            agent["id"],
            agents.UpdateAgent(
                expected_revision=agent["revision"], configuration=configuration(["missing"])
            ),
        )
    assert error.value.detail["code"] == "unknown_skill"


def test_an_agent_without_skills_reads_and_is_stored_as_before(store):
    agent = agents.create(store, configuration())
    assert "skillIds" not in agent["configuration"]
    with store._connect() as db:
        stored = db.execute(
            "SELECT configuration FROM agent_versions WHERE agent_id=?", (agent["id"],)
        ).fetchone()[0]
    assert "skillIds" not in stored
    assert agents.AgentInput.model_validate_json(stored).skillIds == []
    imported(store)
    with_skills = agents.create(store, configuration(["review"], name="With"))
    assert with_skills["configuration"]["skillIds"] == ["review"]


def test_a_picked_skill_still_loads_whole_and_an_older_saved_turn_still_reads(store):
    picked = imported(store, "tone", "Be brief.")
    sid = store.create_session()
    submissions.reserve(store, "text_source_request", sid, "Look", {}, skill_ids=["tone"])
    bound = submissions.bind(store, "text_source_request")
    execution = session_settings.execution(store, sid, turn_id=bound["turn_id"])
    [text] = [message.content for message in skills.messages(execution)]
    assert text.startswith("The owner explicitly selected this skill") and "Be brief." in text
    # A turn saved while an agent's skills were always loaded.
    [older] = skills.messages({"skills": [{**picked, "source": "agent"}]})
    assert older.content.startswith("The owner attached this skill to the agent")


def test_an_agent_conker_files_carries_no_skills(store):
    from pi.agents import agent_requests

    imported(store)
    with pytest.raises(ValueError):
        agent_requests._checked("agent", configuration(["review"]).model_dump())
    assert agent_requests._checked("agent", configuration().model_dump()).skillIds == []


OPEN = json.dumps({"tool": open_skill.OPEN_SKILL, "args": {"skill": "review"}})


def sent(messages):
    return "\n".join(message.content for message in messages)


def test_opening_skills_leaves_the_turn_its_full_number_of_actions(store):
    imported(store)
    gate = FakeGate()
    loop, _ = build(store, [OPEN, *[CALL] * 4, "Done."], gate)
    result = loop.run_turn(store.create_session(), "go", request_id="full_steps_request")
    assert result["message"]["content"] == "Done."
    assert len(gate.invocations) == loop.max_tool_steps == 4


def test_a_model_that_only_opens_skills_still_stops(store):
    imported(store)
    loop, provider = build(store, [OPEN] * 20, FakeGate())
    with pytest.raises(TurnFailed):
        loop.run_turn(store.create_session(), "go", request_id="endless_open_request")
    assert len(provider.sent) <= open_skill.MAX_FREE + loop.max_tool_steps + 2


def test_a_long_skill_is_whole_in_its_turn_and_never_fills_the_chat(store):
    imported(store, body="\u5b57" * 31000)
    sid = store.create_session()
    loop, provider = build(store, [OPEN, "Done.", "Second."], FakeGate())
    loop.run_turn(sid, "First words", request_id="long_skill_request_1")
    assert sent(provider.sent[1]).count("\u5b57") == 31000
    assert "\u5b57" not in "".join(str(row["content"]) for row in store.messages(sid))
    result = loop.run_turn(sid, "thanks", request_id="long_skill_request_2")
    assert result["session_id"] == sid and result["forked_from"] is None
    later = sent(provider.sent[2])
    assert "\u5b57" not in later and open_skill.CLOSED in later


def test_an_opened_skill_he_turns_off_is_gone_even_within_the_turn(store):
    imported(store, body="Secret checklist.")
    sid = store.create_session()
    execution = session_settings.execution(store, sid)
    record = json.dumps(
        {"tool": open_skill.OPEN_SKILL, "result": opened(store, sid, "review").result}
    )
    assert "Secret checklist." not in record

    def seen(execution=execution, current=True):
        return open_skill.expand(store, "tool", record, execution=execution, current=current)

    assert "Secret checklist." in seen() and "Secret checklist." not in seen(current=False)
    bare = chat_with(store, agents.create(store, configuration(name="Bare")))
    assert "Secret checklist." not in seen(session_settings.execution(store, bare))
    skills.set_state(store, "review", skills.State(expected_revision=1, enabled=False))
    assert "Secret checklist." not in seen()


def test_a_message_queued_before_skills_were_opened_when_needed_still_runs(store):
    skill = imported(store)
    sid = chat_with(store, agents.create(store, configuration(["review"])))
    queue.enqueue(store, sid, queue.Enqueue(request_id="queued_before_upgrade", text="hi"))
    with store._connect() as db:
        snapshot = json.loads(db.execute("SELECT snapshot FROM queued_turns").fetchone()[0])
        snapshot["execution"]["skills"] = [{**skill, "source": "agent"}]
        db.execute("UPDATE queued_turns SET snapshot=?", (queue._encode(snapshot),))
        db.commit()
    assert not queue.read(store, sid)["paused"]
