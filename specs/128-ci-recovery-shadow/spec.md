# 128: CI recovery shadow

## Outcome

A maintainer can replay reviewed CI records and see what actually ran, what
failed first, and what safe next step is suggested without rerunning blindly.

- An exact candidate with required evidence missing, stale or contradictory
  is not ready. A skipped check or a green enclosing job on the wrong runner
  does not satisfy a required check.
- An interruption eligible for another attempt produces one bounded,
  targeted recommendation. Replaying the same records produces the same
  intent. Uncertain acknowledgement, an active run or changed input must
  not cause another proposed action.
- A repeatable test, visual reference or timeout failure preserves its
  first evidence and calls for diagnosis rather than an automatic retry.
- Live progress shows only the last observed event and its time. Neither
  progress nor the pilot is a substitute for the current release verdict.

This draft is advisory only. It does not call GitHub, dispatch, approve, deploy,
change a baseline, control the current gate, or require a new permission.
