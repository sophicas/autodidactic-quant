# Mandatory research memory

[Dispatch](roles/ORCHESTRATION.md) · [Store and review commands](SELF_LEARNING_AGENT_ARCHITECTURE.md#using-the-local-store) · [Desk authority](roles/STRUCTURE_RULES.md#paper-custody)

The main Codex session acts as Research Director (RD) and owns setup, retrieval and ingestion. Use role `RD` and the Director’s stable actor ID for coordination, direction and delivery. Record each specialist’s own role and actor for their decisions. Never ask the user to maintain a parallel notebook. This applies to planning, investigation, validation, allocation, reporting, corrections and paper operations. Repository maintenance, help, list and describe need no study. Emergency containment always precedes bookkeeping.

## Bind the audience once

Use one persistent SQLite database per authorised audience **outside the repository**. Reuse the same store across compatible studies and chats. For the user's private local studies use an existing configured private store, or on first setup a dedicated directory under the user's local application data such as `AutodidacticQuant/private`. Verify access before reading. Never substitute an empty database for a missing, inaccessible or damaged one. Test and production stores are separate. Store files and profiles are private. Scope filtering does not authenticate readers.

On a verified first setup create the directory, then run `python -m scripts.memory --store ABSOLUTE_PATH.sqlite3 init`. The tool refuses to overwrite an existing file. No seed, raw feed, protected finding, user identifier, file content or credential belongs in a profile, summary or record. Use opaque references to external evidence.

## Begin each assignment

RD creates a small external JSON profile per task. Here is an example with a Windows path to replace with the actual location.

```json
{
  "store": "C:/private/quant/research.sqlite3",
  "scope": "private.US.daily.development",
  "study": "S02",
  "version": "v1",
  "topic": "MPS",
  "actor": "researcher-01",
  "role": "QR",
  "task": "design.v1",
  "parents": []
}
```

- Use the same scope for compatible market, clock, evidence stage and audience. Keep the topic stable across related studies. Use a short searchable subject. Search requires every term to match.
- Bind the accountable actor and role to the task. Use distinct task IDs for parallel branches, different owners and new revisions. Pin upstream event IDs and any accepted lessons actually used in `parents`. The first independent task may have none. Do not pin every search hit. Do not reuse an invalidated input.
- Prefer explicit `--workflow FILE` for parallel work. For a single task set `AQ_WORKFLOW` in the current process to its absolute profile path. Keep this variable out of global settings and protected evaluators.

```powershell
$env:AQ_WORKFLOW = 'C:/private/quant/S02-design.json'
python -m scripts.workflow begin
python -m scripts.workflow context
```

**Begin before dispatch.** The command retrieves checkpoints, active holds, exposure notices, accepted guidance and relevant study events. It opens a first event and checkpoint or returns the existing task without resetting it. Read the response, including unchanged restrictions on an empty search. If truncated, follow up with focused [recall](SELF_LEARNING_AGENT_ARCHITECTURE.md#using-the-local-store). A missing result cannot establish freshness. Check the actual mandate, dated versions and release permissions. Send only the relevant authorised slice to the worker.

## Run and receive

Use the usual `python -m scripts run ...` or `python -m scripts replay ...`. RD runs the commands with the bound profile. Workers without store access supply their requests to RD. Direct Python studies use `scripts.core.dispatch.execute(..., workflow=path, memory_receipt=receipt)` with an empty dictionary for the receipt. The environment variable works there too.

Each dispatch independently refreshes context before computation and checks it again under a write lock before returning evidence. It saves an event and advances the task checkpoint together, including blocked results and calculations that raise. The compact response includes `memory.saved`, the new token, guidance and controls. Full outputs and saved evidence keep their original digest and contain no knowledge base responses. Calculator events use the topic `calculation` to keep study search focused. Final reports retain their declared verdict under the study topic. No automatic inference from prose or ingestion of tool payloads occurs. A successful calculation does not prove that subsequent file delivery succeeded.

## Accept a handoff or close a study

**Use the handoff itself as the ingestion request.** For each material non-calculator decision, approved release, warning, assessment, correction or delivered report, RD sends one released JSON receipt to `python -m scripts.workflow record --input FILE` or uses `--input -` with UTF-8 stdin. Never ask a role to duplicate the decision in separate memory records. Use the latest token returned for this task. For full outputs obtain it with `context` and verify the task head. Example for a validation task with its own MV profile follows.

```json
{
  "id": "S02.MV1",
  "visibility": "released",
  "token": "REPLACE_WITH_CURRENT_CONTEXT_TOKEN",
  "parents": ["S02.B1"],
  "outcome": "inconclusive",
  "evidence": "S02.validation.v1",
  "summary": "The interval crosses the target. The development claim remains open.",
  "next": "Refer the uncertainty to the director.",
  "remaining": "0 further trials",
  "exposure": "Development window already inspected.",
  "lesson": {
    "summary": "A forecast made before the opening gap needs a new horizon for post-open entry.",
    "conditions": "After-close signal with next-open entry.",
    "invalidate": "Verified earlier exposure or entry-aligned forecast."
  }
}
```

- `parents` lists additional evidence. The current task chain and profile parents are linked automatically. Event IDs must be unique across the store. `outcome` is a short identifier. Include the actual scope, comparison, uncertainty, exclusions, objections and limitations in the released summary or the referenced record. Keep the original decision time with the source.
- Optional `hold` and `exposure` fields mirror cleared restrictions and survive evidence withdrawal. Optional `lesson` proposes guidance. Adding a verified `check` ID proposes a procedure. Both require independent review through the existing [pending and review flow](SELF_LEARNING_AGENT_ARCHITECTURE.md#record-fields). Self-review leaves the proposal pending. The tool does not invent decisions, lift controls or publish unreviewed knowledge.
- The command returns committed IDs and fresh context. Verify the receipt before advancing. For the next task use the event ID as a parent. At closeout record the final disposition and any actual PRA delivery or failure, then verify the final checkpoint, remaining allowance, controls and pending lessons. Record a released blocker when a route stops early.
- On a stale token, interrupted commit or failed output, use `context` and `history` first. Reconcile the original attempt before retrying. Do not spend another trial to repair a write. For a withdrawn head follow [withdrawal handling](roles/ORCHESTRATION.md#research-memory), then supply `repair` equal to its withdrawal ID with valid replacement parents. Never carry a revoked dependency into the repair.

If release rights, the profile, lookup, evidence or write are missing, hold the affected route. Warn and contain incidents immediately. Custody operations stay on the isolated desk and share only explicitly released receipts via RD. A database commit, token or retrieved record grants no authorisation. The tools cannot intercept chat-only actions or enforce access outside the workflow. See [outstanding custody checks](../issue.md#self-learning-and-custody).
