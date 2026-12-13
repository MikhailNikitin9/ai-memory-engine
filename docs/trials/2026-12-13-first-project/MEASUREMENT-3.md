# Three-arm measurement — 2026-12-13

The question left open by the first two comparisons ([REPORT.md](REPORT.md)): the session with the engine
made half as many calls to the model — is that the engine, or would an agent told to batch its greps get the
same without it?

## Set-up

Nine new Claude Code sessions (desktop app, model `claude-fable-5-2`) in the project folder, read-only, the
same 12 questions as comparison 2 (from the project's blind set). Engine: the version before the short answer. Three arms,
three runs each:

- **A1 — grep as it comes.** No engine; search the files the usual way.
- **A2 — grep in batches.** As A1, plus the instruction to issue every foreseeable independent tool call in
  parallel in one message.
- **B — engine.** `memory_search` once per question, with the same batching instruction; files are searched
  directly only when the engine's answer is not enough.

The same for all: read the questions from one file, check every answer once against the lines of its
source, answer in 1–3 sentences with `path:lines`, write nothing. Usage is read from the session logs.

## Cost

Mean of three runs (lowest – highest). Cost units = input + cache write × 1.25 + cache read × 0.1 +
output × 5.

| | A1 — grep as it comes | A2 — grep in batches | B — engine |
|---|---|---|---|
| Calls to the model | 10 (7–14) | 10 (9–11) | 5 (5–6) |
| Context added by tool calls and results, tokens | 26 182 (20 918–30 489) | 34 187 (28 072–37 545) | 29 112 (27 538–30 866) |
| Output tokens | 5 589 (4 579–7 131) | 6 464 (6 181–6 885) | 3 991 (3 913–4 132) |
| Size of tool results, characters | 51 001 | 69 143 | 58 841 |
| Cost units | 199 332 (151 233–250 028) | 216 214 (201 349–226 884) | 149 519 (143 382–153 126) |
| Against A1 | — | +8 % | **−25 %** |
| Time of the session | 56 s | 65 s | 75 s |

The fixed context at the start was about 84 700 tokens in every session. How much of it the first call found
in the cache differed between sessions; with the first call counted the same way for all, the engine is
20 % cheaper than A1 and 25 % cheaper than A2.

## Reading

- **The batching instruction did not help grep.** The same ten calls, more text read, 8 % dearer. An agent
  already packs several greps into one shell call; its extra turns go to follow-up searches after the first
  results, and an instruction does not remove them.
- **The halved number of calls comes from the engine**, not from the agent's habits: 5 calls against 10 in
  both grep arms.
- **The engine does not reduce the text read.** Its answers added as much context as grep (+11 % against
  A1). The whole saving is in the number of calls, each of which re-reads the fixed context, and in the
  shorter output.
- **The engine is steadier.** Its three runs differ by 7 %; the grep runs by 65 %. The cheapest grep run
  cost as much as an engine run; the dearest cost 1.7 times more.
- **It is slower**: 75 s against 56 s.

## Accuracy

On 11 of the 12 questions all nine sessions gave the same answer in substance. On one question — a
question in one language about a document in another — all three engine sessions cited the section that
states the reason, and all six grep sessions answered that the project gives no further reason. Counted
against the key written before comparison 2: **engine 12 of 12 in each run, grep 11 of 12 in each run.**

## Limits

- Twelve "find and answer" questions on one project; in ordinary work searching is only part of the cost.
- Three runs per arm: the spread is seen, not measured well.
- The sessions ran partly in parallel, so times are rough.
- The accuracy was judged by the person who ran the measurement, from the sessions' final answers.
- Where the saving can still grow: the engine's answers were 1 500 tokens each by default — the text read is
  the part it did not reduce.

## Repeat with the short answer (later the same day)

After the changes that followed this measurement — "nothing found" without quotes, call lines, and the short
layout (two generous quotes, the rest as addresses, a one-line header) — the engine arm was run again: three
sessions, the same questions, the same rules, engine with all three changes.

| Mean of three runs | Grep as it comes | Engine before | Engine, short answer |
|---|---|---|---|
| Calls to the model | 10 | 5 | 5 |
| Context added by tool calls and results, tokens | 26 182 | 29 112 | **22 276** |
| Size of tool results, characters | 51 001 | 58 841 | 42 733 |
| Output tokens | 5 589 | 3 991 | 4 418 |
| Cost units | 199 332 | 149 519 | 147 257 |
| Cost units, first call counted the same way for all | 254 873 | 205 060 | 193 735 |
| Against grep (same-way count) | — | −20 % | **−24 %** |
| Correct, of 12 | 11, 11, 11 | 12, 12, 12 | 12, 12, 12 |

- **The text the engine adds fell by 23 %** and is now below grep's (−15 %); before, it was above (+11 %).
- **The cost of the session barely moved: −2 % as logged, −6 % counted the same way.** The line set in advance
  (at most 135 000 units) was not met. The reason is arithmetic: about 72 % of such a session's cost is the
  client's fixed context (about 85 000 tokens, written once and re-read on each of the 5 calls); the engine's
  text is about 17 % and the output 11 %. Halving the text can move the total by a few per cent only.
- **The number of calls did not fall**: one call reads the questions and loads the tool, one makes the
  searches, one checks the answers against the source — which the rules of this measurement require — and
  the rest write the answer.
- The three runs differ by 1 %.
- Times are not comparable: these three sessions ran at once and the engine answers one question at a time.

What this means: with a client whose fixed context is this large, the engine's saving is the halved number
of calls (−24 % against grep here), and shorter answers add little. They matter in proportion to how small
the client's fixed context is.
