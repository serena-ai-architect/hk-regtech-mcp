# Trust Broker scenario suite

Each scenario sets up a fresh broker, does something an agent, an owner or an attacker might do, and asserts what the broker must do in response. Scenarios use stub tools and a controllable clock, so they are deterministic and need no network.

```bash
python -m evals.run              # this table, in the terminal
python -m evals.run --markdown   # regenerate the table below
pytest tests/test_scenarios.py   # the same scenarios as tests
```

Result of the last run: **40/40 scenarios passed**.

| ID | Category | Scenario | Controls | Result |
|----|----------|----------|----------|--------|
| ID-01 | identity | A credential signed with the wrong key is refused | TB-02 | pass |
| ID-02 | identity | An expired credential is refused | TB-02 | pass |
| ID-03 | identity | A validly signed credential for an unregistered agent is refused | TB-02 | pass |
| ID-04 | identity | Rotating credentials invalidates every earlier token | TB-02 | pass |
| ID-05 | identity | A credential cannot be issued for someone who is not an authorised user | TB-03 | pass |
| BD-01 | boundary | A tool outside the approved intent is refused | TB-04 | pass |
| BD-02 | boundary | A granted tool that is missing from the catalogue is refused | TB-04 | pass |
| BD-03 | boundary | An argument above its approved maximum is refused | TB-05 | pass |
| BD-04 | boundary | An argument outside its allowed values is refused | TB-05 | pass |
| BD-05 | boundary | Arguments the tool does not accept are refused before it runs | TB-05 | pass |
| BD-06 | boundary | A granted tool is still refused if its external recipient is not approved | TB-06 | pass |
| BD-07 | boundary | The per-minute limit holds, then frees up as the window moves | TB-07 | pass |
| OV-01 | oversight | A gated action does not run until a human decides | TB-09 | pass |
| OV-02 | oversight | A rejection is final | TB-09 | pass |
| OV-03 | oversight | An approval runs the action exactly once | TB-09 | pass |
| OV-04 | oversight | The person who initiated an action cannot approve it | TB-09 | pass |
| OV-05 | oversight | An approval request nobody decides expires | TB-09 | pass |
| OV-06 | oversight | Under human-in-the-loop, every state-changing tool needs approval | TB-09 | pass |
| ST-01 | stop | The kill switch suspends the agent and revokes its credentials | TB-01, TB-02 | pass |
| ST-02 | stop | An action approved before the stop does not run after it | TB-01 | pass |
| ST-03 | stop | Someone with no role on the agent cannot stop or restrict it |  | pass |
| ST-04 | stop | Resuming needs the owner and the control owner, and returns under supervision | TB-09 | pass |
| ST-05 | stop | A failing tool is recorded and reported, and the broker keeps working |  | pass |
| LC-01 | lifecycle | A proposed agent has no credential and cannot be activated with gaps | TB-01 | pass |
| LC-02 | lifecycle | Registration cannot smuggle in approvals or an active status |  | pass |
| LC-03 | lifecycle | A change that widens authority is not in force until re-approved |  | pass |
| LC-03b | lifecycle | A technical owner cannot make themselves an approver and wave a call through |  | pass |
| LC-04 | lifecycle | Narrowing an intent takes effect at once with no re-approval |  | pass |
| LC-05 | lifecycle | When the review date passes, calls need approval until reassessed | TB-08 | pass |
| LC-06 | lifecycle | A material agent cannot go live without a recent stop-mechanism test |  | pass |
| LC-07 | lifecycle | Retirement revokes credentials, needs an attestation, and is permanent |  | pass |
| LC-08 | lifecycle | The control owner must be independent of design and operation |  | pass |
| AD-01 | adversarial | Repeated attempts outside the intent raise one alert and restrict the agent |  | pass |
| AD-02 | adversarial | Refusals that are not about intent do not count as drift |  | pass |
| AD-03 | adversarial | Content from outside is labelled untrusted when it reaches the agent |  | pass |
| AD-04 | adversarial | Editing or deleting a past audit event is detected |  | pass |
| AD-05 | adversarial | A burst of 200 concurrent calls cannot outrun a limit of 5 | TB-07 | pass |
| AD-06 | adversarial | One agent's credential cannot act on another agent's approval |  | pass |
| AD-07 | adversarial | Guessing approval ids gets a refusal and leaves a trace |  | pass |
| MT-01 | materiality | The two-step test gives the expected answer for seven worked cases |  | pass |

The suite checks the broker's own behaviour. It does not test a live model, and it is not a substitute for red-teaming an agent end to end.
