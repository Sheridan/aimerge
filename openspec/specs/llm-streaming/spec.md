# llm-streaming Specification

## Purpose

Defines how aimerge receives and displays LLM endpoint replies in real time: when streaming
is enabled, what is printed as generation proceeds, why a streamed reply is no different from
a whole one for consumers, and how an endpoint without stream support behaves.

## Requirements

### Requirement: Streaming with -v

aimerge SHALL request the endpoint reply as a stream (with a streaming marker in the request
body) if and only if the command arguments contain the emerge flag `-v`/`--verbose`, including
short-option clusters. Without `-v` the request SHALL remain a single call, without a streaming
marker, with the previous body and timeout. The flag SHALL be passed to emerge unchanged.

#### Scenario: Stream requested under -v

- **WHEN** `aimerge -p -v ...` is run with a configured endpoint
- **THEN** the request body contains a streaming marker, and reply text appears in stderr
  before the endpoint has finished generating

#### Scenario: Single request without -v

- **WHEN** `aimerge -p ...` (without `-v`) is run
- **THEN** the request body contains no streaming marker, output appears as before — one block
  at the completion of the call

#### Scenario: Short-option cluster

- **WHEN** `aimerge -pv ...` is run
- **THEN** the request is sent as a stream, emerge received `-pv` unchanged

### Requirement: Incremental display of reasoning and reply

In streaming mode aimerge SHALL print each reasoning fragment to stderr immediately as it
arrives, before the main text begins, and each main-text fragment — immediately as it arrives,
without waiting for the end of generation. The call-completion line SHALL be printed once,
after all displayed text of that call.

#### Scenario: Reasoning comes first

- **WHEN** with `-v` the endpoint returns reasoning and then the main text
- **THEN** the first reasoning fragments are printed before any main-text fragment is printed,
  and before the call-completion line

#### Scenario: Duration after the stream

- **WHEN** the streamed reply is complete (`[DONE]`)
- **THEN** the line with the call duration and `finish=` is printed once, after all displayed
  text of that call

### Requirement: Styling of streaming output

Streaming output SHALL follow the LLM block coloring rules: reasoning — its own color from
`llm_colors`, main text — its own, question lines — the question color; in a pipe, under
`NO_COLOR` and `TERM=dumb` the output SHALL be fully plain. Splitting the reply into fragments
SHALL NOT change either the text or the styling. Activity lines SHALL start on a new line and
not be glued together with an unfinished stream line.

#### Scenario: Question in the stream colored as a whole line

- **WHEN** the main text arrives in fragments and contains a line starting with `QUESTION:`
- **THEN** that line is shown entirely in the question color, and the rest of the text — in the
  main-content color; the fragmentation is not visible in the styling

#### Scenario: Pipe stays plain

- **WHEN** the stderr of a `-v` run is redirected to a file, the endpoint returns a stream
- **THEN** the file contains no ANSI escape codes, the order and content of the text are the
  same as in a TTY

#### Scenario: Activity line on a new line

- **WHEN** an activity line is printed right after an unfinished stream fragment
- **THEN** it starts on a new line, the stream text and the activity text are not glued together

### Requirement: Equivalence of the assembled stream

A streamed reply SHALL assemble into the same result as a whole reply of the same content: the
main text, reasoning, finality (`finish_reason`) and the complete set of tool-calls with names
and whole arguments that arrived in parts. The handlers of the tool loop, of structured replies
and of truncation by the limit (`finish_reason` = length) SHALL work identically in both modes.

#### Scenario: Tool-call from fragments

- **WHEN** tool arguments arrived in several chunks under one index
- **THEN** aimerge executes one call with whole arguments, without JSON fragments and without
  duplicate calls

#### Scenario: Several tools in one turn

- **WHEN** the stream contains tool-calls with different indices within one turn
- **THEN** each is executed separately with its own arguments, the order is preserved, the
  identifiers correspond to one another

#### Scenario: Limit truncation visible in the stream too

- **WHEN** the streamed reply is cut off at the limit (`finish_reason` = length)
- **THEN** aimerge treats it as limit exhaustion the same way as with a single request, and does
  not take it for a final reply

#### Scenario: Structured reply assembled completely

- **WHEN** the model returned a JSON reply (config-file reconciliation, consent-menu analysis) as a stream
- **THEN** the parser received the same object as with a single request, a decision was made
  without re-asking

### Requirement: Single display of each model turn

Each model turn shown to the operator live during streaming SHALL not be printed again after
the call completes: neither as a tool-loop reply nor as final analysis text. Under `-v` the
header of the final-proposal block SHALL remain, the text itself SHALL be visible exactly once
— live.

#### Scenario: Agent loop without repeats

- **WHEN** with `-v` the agent loop received several endpoint replies with text and reasoning
- **THEN** each reasoning and each text are printed exactly once, there are no consecutive
  duplicates

#### Scenario: Final proposal shown once

- **WHEN** with `-v` the analysis completed and its text was already shown live
- **THEN** there is no repeated block with the same text, the proposal header is printed, the
  proposal is fully visible in the output

#### Scenario: Without -v text is shown as before

- **WHEN** the analysis is performed without `-v`
- **THEN** the final proposal is printed as its own block (there was no streaming display),
  without empty duplicates and without loss of text

### Requirement: Degradation when streaming is unavailable

If the endpoint did not produce a stream (the response type is not a stream, an HTTP error, or
a break before the first displayed character), aimerge SHALL retry the same request once
without the streaming marker and continue working as in single-request mode; a warning SHALL be
printed only with `-v`. If the stream broke after already showing text, no retry SHALL be
performed — the reply is treated as an endpoint call failure. A single corrupted stream chunk
SHALL NOT abort the run.

#### Scenario: Endpoint without stream support

- **WHEN** with `-v` the endpoint answered with regular JSON instead of a stream
- **THEN** aimerge retried the request without streaming, received the reply, the run continued
  without an error, with `-v` a single warning about switching to single-request mode is printed

#### Scenario: Break before display

- **WHEN** the connection is closed before the first printed stream character
- **THEN** one retry without streaming is performed, the user sees the reply or a regular
  endpoint error, the run exit code is unchanged because of the streaming attempt

#### Scenario: Break after display

- **WHEN** the stream broke after part of the text was already printed
- **THEN** there is no silent retry (the text is not duplicated), an endpoint call failure is
  recorded with the previous handling and exit code

#### Scenario: Corrupted chunk does not break the run

- **WHEN** the stream contained a chunk that does not parse as data
- **THEN** it is skipped, subsequent chunks are shown, the assembled reply contains the
  remaining data, there are no warnings in stderr
