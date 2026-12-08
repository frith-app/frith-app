# Interactive questions for Code agents

## Problem

Code mode already has reusable question, form, and sign-in cards, but those cards were wired only to Claude Code's stream-json adapter. Qwen Code's `ask_user_question` tool and ACP agents' MCP elicitation requests could not reach them. OpenCode uses ACP form elicitation for its built-in `question` tool when the client advertises `elicitation.form`.

## Design

- Normalize Qwen Code's `ask_user_question` permission request into the existing question card shape. The card keeps answers keyed by question text; the Qwen daemon receives its required index-keyed `updatedInput.answers`.
- Advertise ACP form elicitation. Route `elicitation/create` in `form` mode through the existing form card and schema validation; route safe `url` requests through the existing sign-in link card. Decline unsupported modes and unsafe links.
- Keep an ACP elicitation pending until the user answers, validate required fields and allowed values before responding, and cancel a pending elicitation when the session stops.
- Reuse the current Code cards and one-time answer flow. Claude Code behavior stays unchanged.

## Coverage

- Qwen shared-daemon question normalization, answer mapping, and one-time permission response.
- ACP capability declaration, form normalization, answer validation, and accepted response.
- Existing schema validation for values, types, and enumerated choices.
