# Auto settings

In Auto mode the composer asks Pi for settings before the owner sends a message. Runtime
`POST /models/auto-settings` takes `{text, session_id?, harness_disabled?, mode?}` and returns:

```json
{"complexity": "hard", "think": true, "research": "web",
 "reasons": {"complexity": "...", "think": "...", "research": "..."},
 "modelId": "routing-model-id", "configurationRevision": 3}
```

The routing role's model (for example Jev) makes the proposal. The owner sees every value with its
reason and may change any of them; the composer then shows Custom. Sending uses the values on
screen, so the proposal itself decides nothing.

Rules:

- `mode` (`auto`, `fast`, `balanced` or `deep`, default `auto`) is a bias, not a table: the routing
  model is told what the owner wants (cheap and quick, balanced, thorough) and decides every value
  itself. When the answer role offers two or more models, the reply may also carry `answerModelId`,
  the one it chose from that list (with `reasons.model`); an id that is not on offer is dropped. `modelId`
  stays the routing model that made the proposal, not the model to answer with.
- The request reads the typed draft and, with a `session_id`, the chat's last 6 messages (1,000
  characters each; excluded, redacted and forgotten messages are left out). It saves nothing and grants nothing; privacy, model
  eligibility, budgets and ToolGate apply when the message is sent.
- Three settings plus one reason each , and optionally a fourth, `effort` (light, medium, high or max) with `reasons.effort`; a reply without effort is still valid and carries none, and an effort without its reason (or the reverse) fails closed. Unknown keys, unknown values,
  non-boolean `think` or missing reasons fail closed with 503; the owner chooses the settings.
- Nothing that cannot run: `think` comes back false while no thinking model is turned on, and
  `research` comes back `off` while the chat's agent cannot use `research.web`, each with that as its
  reason. Otherwise Pi would refuse the message itself.
- A code fence or text around the JSON is ignored, and a reason over 160 characters is cut.
- No helpers, no proposal: a chat (or a new-chat draft) with harness processing disabled gets 409,
  and no model is called. An unknown or forgotten conversation gets 404; no model catalogue gets 503.
- The browser may call it with a signed-in session and no fresh password proof, like starting a turn.

Complexity has two levels with a real effect. **Hard** sends `is_analysis` with the turn: the tier
router escalates with reason `analysis`, and a catalogue routing model receives
`ownerHints: {"complexity": "hard"}` beside the task. **Easy** is the ordinary route. A middle level
arrives when routing has a middle tier.

```sh
python -m pytest tests/test_auto_settings.py -q
```
