---------------------------- MODULE OrderLifecycle ----------------------------
EXTENDS Integers, FiniteSets

CONSTANTS MaxVersion

VARIABLES
    status,
    version,
    was_confirmed,
    terminal_commits,
    total_cents,
    actor_phase,
    actor_obs_status,
    actor_obs_version,
    actor_target

db_vars == <<status, version, was_confirmed, terminal_commits, total_cents>>
actor_vars == <<actor_phase, actor_obs_status, actor_obs_version, actor_target>>
vars == <<db_vars, actor_vars>>

Actors == {1, 2}
Statuses == {"draft", "confirmed", "paid", "cancelled"}
TerminalStatuses == {"paid", "cancelled"}

AllowedTransitions ==
    [ draft     |-> {"confirmed", "cancelled"},
      confirmed |-> {"paid", "cancelled"},
      paid      |-> {},
      cancelled |-> {} ]

Init ==
    /\ status = "draft"
    /\ version = 1
    /\ was_confirmed = FALSE
    /\ terminal_commits = 0
    /\ total_cents \in {0, 1980}
    /\ actor_phase = [a \in Actors |-> "idle"]
    /\ actor_obs_status = [a \in Actors |-> "draft"]
    /\ actor_obs_version = [a \in Actors |-> 1]
    /\ actor_target = [a \in Actors |-> "draft"]

ReadAndValidate(a, target) ==
    /\ actor_phase[a] = "idle"
    /\ target \in AllowedTransitions[status]
    /\ actor_phase' = [actor_phase EXCEPT ![a] = "loaded"]
    /\ actor_obs_status' = [actor_obs_status EXCEPT ![a] = status]
    /\ actor_obs_version' = [actor_obs_version EXCEPT ![a] = version]
    /\ actor_target' = [actor_target EXCEPT ![a] = target]
    /\ UNCHANGED db_vars

CasCommit(a) ==
    /\ actor_phase[a] = "loaded"
    /\ version < MaxVersion
    /\ status = actor_obs_status[a]
    /\ version = actor_obs_version[a]
    /\ status' = actor_target[a]
    /\ version' = version + 1
    /\ was_confirmed' = (was_confirmed \/ actor_target[a] = "confirmed")
    /\ terminal_commits' =
        IF actor_target[a] \in TerminalStatuses
        THEN terminal_commits + 1
        ELSE terminal_commits
    /\ actor_phase' = [actor_phase EXCEPT ![a] = "idle"]
    /\ UNCHANGED <<total_cents, actor_obs_status, actor_obs_version, actor_target>>

CasConflict(a) ==
    /\ actor_phase[a] = "loaded"
    /\ (status # actor_obs_status[a] \/ version # actor_obs_version[a])
    /\ actor_phase' = [actor_phase EXCEPT ![a] = "idle"]
    /\ UNCHANGED <<db_vars, actor_obs_status, actor_obs_version, actor_target>>

ReadAndRejectInvalid(a, target) ==
    /\ actor_phase[a] = "idle"
    /\ target \in Statuses
    /\ target \notin AllowedTransitions[status]
    /\ UNCHANGED vars

Next ==
    \/ \E a \in Actors, target \in Statuses : ReadAndValidate(a, target)
    \/ \E a \in Actors : CasCommit(a)
    \/ \E a \in Actors : CasConflict(a)
    \/ \E a \in Actors, target \in Statuses : ReadAndRejectInvalid(a, target)

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ status \in Statuses
    /\ version \in 1..MaxVersion
    /\ was_confirmed \in BOOLEAN
    /\ terminal_commits \in 0..2
    /\ total_cents >= 0
    /\ actor_phase \in [Actors -> {"idle", "loaded"}]
    /\ actor_obs_status \in [Actors -> Statuses]
    /\ actor_obs_version \in [Actors -> 1..MaxVersion]
    /\ actor_target \in [Actors -> Statuses]

PaidRequiresPriorConfirmation ==
    status = "paid" => was_confirmed

AtMostOneTerminalCommit ==
    terminal_commits <= 1

TerminalStatesNeverReopen ==
    [][(status \in TerminalStatuses) => (status' = status)]_vars

VersionNeverDecreases ==
    [][version' >= version]_vars

TotalNeverMutatesAfterCreation ==
    [][total_cents' = total_cents]_vars

=============================================================================
