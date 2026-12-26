# The link to SENTORIN NEXUS

NEXUS is Sentorin's case and evidence platform. ARGUS can file one thing with a NEXUS case: an **interview
record**. This page says what is in it, what is deliberately not, and how the link stays inside ARGUS's rules.

## What crosses

| Direction | What | Where |
|---|---|---|
| NEXUS to ARGUS | A case reference: case number, case ID, organisation name, time issued. No case content. | Downloaded from the case's Evidence Vault in NEXUS; loaded on ARGUS's home screen ("Case reference from NEXUS"). |
| ARGUS to NEXUS | The interview record: session start and end, protocol, each prompt shown, answers chosen on screen, pauses, the interviewer's timed notes, the consent record. | Review, "Send to NEXUS case…", or "Interview record (for a case file)" to save the file and upload it in NEXUS by hand. |

## What never crosses

No pulse, face or voice measurement. No change from a baseline, no response latency, no blink or pause count, no
"what changed" sentence, no signal summary, no device details. The master specification rules out legal or
forensic decisions, truth scores and suspicion rankings, and says to apply that to APIs and exports. A case file is
exactly where such a number would be read as evidence about a person, so it is not sent.

How that is enforced:

* The record is built from a **whitelist** (`service/argus/nexus_link.py`): a field is in it because the code names
  it. After building, the record is scanned for any measurement field name; finding one is an error and nothing is
  produced.
* NEXUS scans again on arrival and refuses a record that carries one, whoever made it.
* Test: `test_the_record_holds_what_was_asked_and_noted_and_nothing_measured`,
  `test_a_leak_into_the_record_is_an_error_not_a_quiet_extra_field`.

## Consent

The consent page has its own yes: **"Allow a record of this interview to be filed with a case"**, off by default,
with the case number shown when a reference is loaded. Without it no interview record can be made, saved or sent for
that session (`no_consent`); the ordinary reports are unaffected. The record states whether that yes was given.
A practice session has no participant; its record is labelled as a practice session and NEXUS accepts it only in a
synthetic case.

## Sending

* Only when the operator opens the form, reads what will be sent (the exact JSON is one click away), ticks the
  confirmation and presses Send. One record per press. Nothing is queued, retried in the background or sent later.
* The address must be this computer (`http://127.0.0.1…`, `http://localhost…`) or `https://…`. Plain http to
  another machine is refused. Redirects are not followed.
* ARGUS signs in to NEXUS as the interviewer with the e-mail, password and (if NEXUS asks) authenticator code
  typed into the form. The password is used for that one sign-in, lives only in that request's memory, is cleared
  from the form afterwards, and is never stored or logged. ARGUS does not sign the user out afterwards, because
  NEXUS's sign-out ends every session of that user, including the one in their browser; the token is dropped and
  expires on its own (30 minutes by default).
* NEXUS files the record through its ordinary evidence upload: hashed, stored unmodified, custody-logged, with
  "ARGUS interview record export (no measurements)" as the acquisition method.
* A filed record stays in the case. Withdrawing or clearing the ARGUS session afterwards cannot recall it; the
  confirmation says so.

This is the one place ARGUS makes an outbound connection. It is not telemetry and it is never silent: the
"no uploads on its own" line on the consent page is still true, and now says exactly that.

## The record

`schema: argus.interview-record`, version 1. Sealed with a SHA-256 over every other field (canonical JSON), so a
later change to the file is noticed. The seal shows the file is unchanged since ARGUS wrote it; it does not prove
who wrote it. A record built from an imported report says `source: imported`, and NEXUS flags it for review.

## Limits

* Spoken answers are not in the record (ARGUS does not transcribe by default); only answers chosen on screen.
* The session times are this computer's clock.
* The case reference is a routing label, not a credential.
* Whether and how an interview may be used in a case is for the department's counsel. The software does not decide.

## Tested

* `service/tests/test_nexus_link.py` (18 tests): the record's contents, the seal, the consent gate, the case
  reference, the address rules, and sending against a stand-in NEXUS (sign-in, second step, refusals, redirect).
* `validation/nexus_link_e2e.py`: a simulated interview for a NEXUS case, sent from the ARGUS page to a real NEXUS
  test stack, then read on NEXUS's pages; plus the three refusals. 16 of 16 checks on Linux, both services on one
  computer.
* Not tested: Windows, a NEXUS on another machine over https, an account with an authenticator code against a real
  NEXUS (only against the stand-in), a real interview.
