# Claude Code's UI surfaces in Code mode

Claude Code's terminal draws its own components. Headless (`stream-json`) it only says what happened or
asks the host to answer, so each of those needs a component here. Checked against Claude Code 2.1.319 by
running it with Shiel's flags against a scripted model.

## Inventory

| Claude Code does | Shiel shows |
|---|---|
| `AskUserQuestion` | question card |
| `ExitPlanMode` | plan card (approve, approve with Auto, keep planning); the plan stays in the thread |
| `EnterPlanMode`, `status.permissionMode` | the mode pill follows |
| writes its plan file | nothing to approve |
| `TaskCreate` / `TaskUpdate` / `TaskList` / `TodoWrite` | pinned checklist; no step rows |
| `ReportFindings` | findings block |
| `elicitation` (form, url) | form card, link card |
| `CronCreate` / `CronDelete` / `ScheduleWakeup` | approval with details; side panel "Scheduled" |
| background Bash, `Monitor`, agents, workflows | side panel "Background tasks" with Stop; a note when one ends |
| turns it starts itself | session shows as working |
| other tools and MCP tools | approval card with the input |
| local commands (`/context`, `/usage`, …) | output block |
| `api_retry`, compaction | passing status line |
| `/clear`, fallbacks, limits, denials, memory | notes |
| `control_cancel_request` | the card goes away |
| slash commands | `/` menu; ones that open a terminal dialog open Shiel's control or are left out |

## Calls made

- Approving a plan picks Manual or Auto, never Full access, and stays under the account's highest mode.
- A process with background work or scheduled prompts isn't idle-stopped. If its slot is needed for a new
  session and it has been quiet past the idle limit, it gives the slot up.
- Not drawn: `request_user_dialog` (Shiel declares no dialog kinds, so Claude Code takes its no-dialog
  path), hosted-only features (`DesignSync`, cloud sessions, remote control), and image results of tools.
