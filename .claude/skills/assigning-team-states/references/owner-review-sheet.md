# Applying the owner's answers from a review sheet

## Build the sheet

Give the owner one row per team, the answer column first, and an editable **Club** column holding
the stored `club_name`. Say in the sheet's instructions that a wrong club is fixed by typing over
that column. Without one, a club the owner spots as wrong has nowhere to go. A sheet can mix queue
rows with set-only rows (a team asked about that has no pending queue row); when one team has
both, collapse them into one row. Otherwise the second is blocked as "team moved" once the first
applies.

## Apply each answer

Re-read the team, and for a queue row the queue row, just before each write. Skip and report a team
that has moved since the sheet was built, or a queue row that is no longer `pending`. Apply one row
at a time and log each outcome. Then take the first row of this table that matches:

| Sheet row and answer | Write |
|---|---|
| Blank or SKIP | nothing |
| A set-only row, any state | `--set` the answer (a confirm when the team already holds it) |
| Equals the stored state | `--set` that state (a confirm: the owner vouches), then `reject_team_state(p_review_id, p_reviewer)` |
| Equals the row's proposal | `approve_team_state(p_review_id, p_approver)` |
| Any other state | `--set` the answer, then `reject_team_state` |

The stored-state row comes before the proposal row because an R9 "keep" row proposes the stored
state, and Step 6 closes that row with a reject, never an approval. `--set` is Step 7's command,
run with `--execute`; without it the command only prints "Would confirm" or "Would set". Reject a
queue row only after its `--set` has landed: the team holds the answer with `state_source`
`operator`.

`approve_team_state` writes through `apply_team_state`, mirrors the state into `rankings_full`, and
marks the row approved. It raises if the row was already reviewed or the team moved since the row
was filed. `reject_team_state` changes no team and writes no ledger row. Put the owner's answer and
the sheet's name in each `--set` `--reason`, as Step 7 requires.

Use one approver and reviewer stamp for the whole sheet, such as `owner-answer:<sheet name>:<date>`,
and note the time window. `revert_team_states` finds the approvals by that stamp. The `--set` writes
are stamped `operator`, so a revert of them is scoped to `operator` and the window, which also
catches any other hand answer given in that window. A revert reopens no queue row.

Club fixes typed in the Club column go through the `normalizing-club-names` skill's hand-vetted list
once the states are done.
