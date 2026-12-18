---- MODULE OrderState ----
EXTENDS Naturals

CONSTANTS Actors, MaxAttempts

VARIABLES status, version, owner, attempts, effects, phase

vars == <<status, version, owner, attempts, effects, phase>>

Init ==
  /\ status = "created"
  /\ version = 1
  /\ owner = "none"
  /\ attempts = 0
  /\ effects = 0
  /\ phase = "idle"

ReserveConfirm(a) ==
  /\ status = "created"
  /\ attempts < MaxAttempts
  /\ status' = "confirming"
  /\ version' = version + 1
  /\ owner' = a
  /\ phase' = "reserved"
  /\ UNCHANGED <<attempts, effects>>

Send ==
  /\ phase = "reserved"
  /\ phase' = "sent"
  /\ attempts' = attempts + 1
  /\ UNCHANGED <<status, version, owner, effects>>

\* A recipient deduplicates by the stable order ID, including after a lost response.
Accept ==
  /\ phase = "sent"
  /\ phase' = "accepted"
  /\ effects' = IF effects = 0 THEN effects + 1 ELSE effects
  /\ UNCHANGED <<status, version, owner, attempts>>

Rollback ==
  /\ phase \in {"sent", "accepted"}
  /\ status' = "created"
  /\ version' = version + 1
  /\ owner' = "none"
  /\ phase' = "idle"
  /\ UNCHANGED <<attempts, effects>>

FinalizeConfirm(a) ==
  /\ phase = "accepted"
  /\ owner = a
  /\ status' = "confirmed"
  /\ version' = version + 1
  /\ phase' = "idle"
  /\ UNCHANGED <<owner, attempts, effects>>

Cancel(a) ==
  /\ status = "created"
  /\ attempts < MaxAttempts
  /\ status' = "cancelled"
  /\ version' = version + 1
  /\ owner' = a
  /\ UNCHANGED <<attempts, effects, phase>>

Next ==
  \/ \E a \in Actors : ReserveConfirm(a) \/ FinalizeConfirm(a) \/ Cancel(a)
  \/ Send
  \/ Accept
  \/ Rollback

TypeOK ==
  /\ status \in {"created", "confirming", "confirmed", "cancelled"}
  /\ version \in 1..(2 * MaxAttempts + 1)
  /\ owner \in Actors \cup {"none"}
  /\ attempts \in 0..MaxAttempts
  /\ effects \in 0..attempts
  /\ phase \in {"idle", "reserved", "sent", "accepted"}

SingleTransitionInvariant ==
  /\ effects <= 1
  /\ (status = "created") <=> (owner = "none")
  /\ (status = "confirming") <=> (phase # "idle")
  /\ (status = "confirmed") => (effects = 1 /\ version = 2 * attempts + 1)
  /\ (status = "created") => (version = 2 * attempts + 1)
  /\ (status = "cancelled" \/ phase = "reserved") => (version = 2 * attempts + 2)
  /\ (phase \in {"sent", "accepted"}) => (version = 2 * attempts)

TerminalStatesNeverReopen ==
  [][(status \in {"cancelled", "confirmed"}) => UNCHANGED vars]_vars

Spec == Init /\ [][Next]_vars
====
