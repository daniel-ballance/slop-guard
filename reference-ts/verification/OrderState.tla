---- MODULE OrderState ----
EXTENDS Naturals

CONSTANTS Actors

VARIABLES status, version, owner, dispatches

TypeOK ==
  /\ status \in {"created", "confirming", "confirmed", "cancelled"}
  /\ version \in 1..3
  /\ owner \in Actors \cup {"none"}
  /\ dispatches \in 0..1

Init ==
  /\ status = "created"
  /\ version = 1
  /\ owner = "none"
  /\ dispatches = 0

ReserveConfirm(a) ==
  /\ status = "created"
  /\ version = 1
  /\ status' = "confirming"
  /\ version' = 2
  /\ owner' = a
  /\ dispatches' = dispatches

FinalizeConfirm(a) ==
  /\ status = "confirming"
  /\ version = 2
  /\ owner = a
  /\ dispatches = 0
  /\ status' = "confirmed"
  /\ version' = 3
  /\ owner' = a
  /\ dispatches' = 1

Cancel(a) ==
  /\ status = "created"
  /\ version = 1
  /\ status' = "cancelled"
  /\ version' = 2
  /\ owner' = a
  /\ dispatches' = dispatches

Next ==
  \E a \in Actors : ReserveConfirm(a) \/ FinalizeConfirm(a) \/ Cancel(a)

SingleTransitionInvariant ==
  /\ dispatches <= 1
  /\ (status = "created") => (version = 1 /\ owner = "none" /\ dispatches = 0)
  /\ (status = "confirming") => (version = 2 /\ owner /= "none" /\ dispatches = 0)
  /\ (status = "confirmed") => (version = 3 /\ owner /= "none" /\ dispatches = 1)
  /\ (status = "cancelled") => (version = 2 /\ owner /= "none" /\ dispatches = 0)

Spec == Init /\ [][Next]_<<status, version, owner, dispatches>>
====
