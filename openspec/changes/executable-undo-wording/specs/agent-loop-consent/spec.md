# Spec Delta

## ADDED Requirements

### Requirement: Offered repair options state their undo

Each option the repair loop offers that changes the system SHALL show, in the same block as its
consequences and tiers, how that change is undone, using the wording the action itself records.
An option that changes nothing SHALL state that there is nothing to undo.

#### Scenario: Every option states its undo

- **WHEN** the repair loop offers a config edit, a user patch, an overlay copy and a retry for the
  same incident
- **THEN** each of the three changing options carries its undo wording with this run's id, the retry
  states that nothing is undone, and the undo line does not displace the consequence and tier
  information the option already shows

#### Scenario: A question-free run still records it

- **WHEN** the autonomy matrix applies such an option without asking
- **THEN** the decision recorded for that apply carries the same undo wording the menu would have
  shown
