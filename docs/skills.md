# Skills

A skill is the owner's own SKILL.md: instructions for doing one kind of task. He imports and turns
them on under Agents, then Skills.

- **The AI opens them itself.** Each turn the model sees `conker.open_skill` with the names and first
  200 characters of the descriptions of the skills it may open, and reads the one a task calls for. The text
  lasts for that turn; the chat keeps only which skill was opened, and a later turn can open it again
  (`pi/turns/open_skill.py`). Up to three opens per turn do not use up a tool step.
- **Who may open what.** The companion: every skill that is turned on. Another agent: those the owner
  allowed it (`skillIds`, up to 20). A skill turned off or removed is neither listed nor opened.
- **No power.** A skill grants no tool, permission, file or script. Opening one changes nothing, so it
  never asks him and never appears under Handled.
- **Not offered** in calls, team roles, no-harness chats and web or deep research, or when tools
  were skipped at setup or ToolGate is not connected.
- **Picking one for a message** (`skill_ids`, up to three) still loads it whole with that message and
  freezes it with the turn. The dashboard no longer has a button for it.
