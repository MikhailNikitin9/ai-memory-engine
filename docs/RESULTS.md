# Memory engine — results

What is covered: word search, meaning search, code links, the accurate mode (on by default), session
notes, and the changes that followed the first trial with a real client (sections 8b–8e).
All numbers were measured on one real project and re-run independently; a number that is calculated rather
than observed says so. Day-to-day agent work has not been observed yet.

## In one minute

**The problem.** An AI agent starts every session knowing nothing about the project and reads files to
find out. In the test project the documentation is 317 files (about 1.5 million tokens), and one file
with the answer costs up to 42 000 tokens. This is paid again on every question.

**What the engine does.** It answers a question with the few passages of the project's knowledge that
matter — from documents, code and the decision log — each with its file, lines and heading. An answer is
never longer than 1 500 tokens and takes about 2.3 seconds (0.25 s with the accurate step switched off). Nothing leaves the machine.

**Is it worth using? For finding the right passage — yes, with known defects. As a way to save money — about
a quarter of a search session's cost on one project, measured; not yet seen in day-to-day work.**

| | Result | What it means |
|---|---|---|
| Cost of a real agent session, with the engine against without | **about a quarter less** (−24 % to −26 %) — mean of three runs each on 12 questions; grep runs ranged from the engine's cost to 1.7 times more | Sections 8c, 8e. The saving is half as many calls to the model; telling the agent to batch its greps did not give it. The engine now also adds less text than grep (−15 %), which is worth a few per cent. "Find and answer" questions on one project only |
| Correct answers in those trials | **12 of 12 with the engine, 11 of 12 without**, in every one of the runs (the first, unequal trial was mixed) | The one miss without the engine was a question in one language about a document in another |
| The needed passage is in the engine's answer | **40 of 49 questions (82 %)**; it comes first in 31 (63 %) | Measured: the passage is among the first five |
| Blind questions | **19 of 26 passed, all 19 with the right result first** (was 16 first) | Questions written in advance and run once per stage — nothing was tuned on them |
| Speed and size | **2.3–3.3 s depending on the machine's load; about 700 tokens, at most 1 500** | The two best passages quoted, the rest as addresses (section 8e); grep answers in milliseconds |
| Known defect | **2 of 12** questions that have no answer get a confident wrong one, and 1 more only a "matched by meaning — check" line | "Nothing found" and "weak match" no longer fall on correct answers (section 8d); a wrong passage rated high by the second model is still not caught |

**In per cent, against plain file search (grep), real sessions — sections 8c and 8e:**

| | With the engine |
|---|---|
| Cost of a search session | −24 % to −26 % |
| Calls to the model | −50 % (5 against 10) |
| Text added to the agent's context | −15 % |
| Correct answers | 12 of 12 against 11 of 12 |
| Spread of cost between runs | 1–7 % against 65 % |
| Time of the session | about a third longer |

**What the changes of 2026-12-13 gave inside the engine — sections 8d and 8e:**

| | Before | After |
|---|---|---|
| A typical answer | 1 366 tokens | 709 (−48 %) |
| A "nothing found" answer | about 1 400 tokens | about 300 (−79 %) |
| Correct answers wrongly marked "weak match" (new blind set) | 9 of 13 | 0 |
| The engine's text in a session, against grep | 11 % more | 15 % less |
| Cost of a session, against grep | −20 % | −24 % |

**The calculated figure, and why it is not the headline.** Against an agent that opens the one right file
and reads it whole, the engine's answer is 8 750 → 1 778 tokens per question (−80 %, section 2). A real
agent does not work like that: it greps and reads line ranges, which is already cheap. The trials did not
confirm the −80 %.

```mermaid
xychart-beta
    title "Calculated only: tokens per question against reading the whole file (49 questions)"
    x-axis ["Whole file", "Engine's answer"]
    y-axis "Tokens" 0 --> 9000
    bar [8750, 1778]
```

This calculation is cautious on both sides: "without" assumes the agent already knows the right
file and reads only it; "with" charges the engine the whole file again every time its answer missed.

## Words used here

| Word | Meaning |
|---|---|
| Token | The unit AI models are billed in; roughly three to four characters of text |
| Passage | A piece of a document or of code that the engine returns, with its file, lines and heading |
| Needed passage | The passage that really answers the question; fixed in advance for every test question |
| "In the answer" / "comes first" | The needed passage is among the first five passages of the answer / is the very first one |
| Control questions | 61 questions used while building the engine |
| Blind questions | 26 questions written in advance without running the search, run once, never tuned on |
| Word search, meaning search, code links | The three ways the engine looks for passages: by words, by meaning (a small local AI model), by the map of what calls what in the code |
| Accurate mode | An optional slower step: a second local AI model re-checks the order of the passages. On by default since 2026-12-13 (10 passages); can be switched off per question |
| Response time | Time for one question once the service is running |

## Details

### 1. How it was measured

**The test project.** One real project: 317 documentation files (about 1 506 000 tokens), a map of its
code with 41 957 elements and 66 313 links, and a log of 298 decisions.

**The questions.** Each has the needed passage fixed in advance (file and heading).

| Kind of question | Control | What it checks |
|---|---|---|
| Ordinary, in English and Russian | 28 | everyday questions |
| Question in one language, document in the other | 10 | Russian question, English document, and the reverse |
| No answer in the project | 12 | the engine must say "nothing found" instead of guessing |
| About code | 11 | where something is defined, what calls it, names with a typo |

Of the 61 control questions 49 have an answer; these 49 are the base for all cost and "needed passage"
figures. The 26 blind questions are of the same kinds.

**Targets were set before measuring** and are compared with the results in section 3.

**No fitting.** No setting is chosen to make the control questions pass. A candidate rule is measured
first and dropped if the numbers are against it — one was (section 8).

**Conditions.** A laptop (Apple M1, 16 GB). Quality and token figures do not depend on how busy the
machine is. Response times were taken on a quiet machine (no other programs or containers running);
under load they were up to twice as long.

### 2. Cost: how much text the agent reads

*This section is a calculation, not a measurement. What was measured in real sessions is in sections 8c and
8e, and it is smaller.*

On the 49 questions that have an answer:

| | Without the engine | With the engine | Difference |
|---|---|---|---|
| All 49 questions, tokens | 428 761 | 87 099 | −341 662 (−80 %) |
| Average per question | 8 750 | 1 778 | 4.9 times less |
| Per 1 000 questions | 8.75 million | 1.78 million | 6.97 million saved |

How each side is counted:

- **Without the engine — calculated, not observed.** The agent is assumed to know which file holds the
  answer and to read only that file, whole. This is the best case for the agent: what it spends on
  *finding* the file is not counted.
- **With the engine — measured.** The agent pays for the engine's answer on every question (61 011
  tokens in all). For the 9 questions where the needed passage was not in the answer, it is charged the
  whole file as well (26 088 tokens), as if it then had to read it.

If the engine never missed, the result would be 61 011 tokens — 7.0 times less (−86 %).

These figures are for the current default mode (accurate mode on, 40 of the 49 found), recalculated on
2026-12-13. Before that mode the same calculation gave 97 089 tokens (−77 %, 35 of the 49 found).

**Where the saving comes from.** An answer has a fixed size; a file does not.

| Per question | Tokens |
|---|---|
| Engine's answer | 1 334 typical, 1 498 the largest (at that stage; about 700 since the short answer, section 8e) |
| File with the answer | 587 the smallest, 2 209 typical, 8 750 on average, 42 421 the largest |

For a typical file the saving is modest: 2 209 → 1 334 tokens (−40 %). Most of the saving is made on
large files — 5 of the 49 are over 25 000 tokens. For 9 small files there is no saving at all.

**In money.** Saving = tokens saved × the price of input tokens of the model in use × the number of
questions. The number of questions an agent asks per day has not been measured yet, so no sum is given.

### 3. Quality: does the answer contain what is needed

```mermaid
xychart-beta
    title "49 questions that have an answer: where the needed passage is, %"
    x-axis ["In the engine's answer", "Comes first", "Not in the answer"]
    y-axis "% of 49 questions" 0 --> 100
    bar [82, 63, 18]
```

| Kind of question | Result | Target set in advance | Met |
|---|---|---|---|
| Ordinary (28): in the answer / comes first | 26 / 20 | at least 24 / 16 | yes |
| Other language (10): in the answer | 6 | at least 5 | yes |
| Where is it defined (3): among the first three | 3 | 3 | yes |
| Document that mentions a code name (3): in the answer | 3 | 3 | yes |
| What calls it (3): the caller is listed | 3 | 3 | yes |
| Name with a typo or written partly (2) | 2 | none yet | — |
| No answer in the project (12): engine says so | 10 (9 since the four match states, section 8d) | at least 11 | **no** |
| Longest answer | 1 498 tokens | at most 1 500 | yes |
| Response time | 2.3 s | at most 3 s with the accurate mode (2 s without it) | yes |

The chart and the table show the state after stage 4 (2026-12-13, accurate mode on). Before that stage the
chart read 71 / 47 / 29.

Why this counts as success: every target that was set in advance is met except one, and the exception
is named as the main open defect rather than hidden.

**How quality grew** on the first 30 questions, the only set that existed from the start:

| Stage | In the answer | Comes first |
|---|---|---|
| Word search only | 22 of 30 | 14 of 30 |
| + meaning search | 26 of 30 | 19 of 30 |
| + fixes | 26 of 30 | 21 of 30 |

These 30 questions were used while building, so this shows progress, not proof; the proof is the blind
questions below.

### 4. Blind questions

26 questions written in advance without running the search, run once.

| | Result |
|---|---|
| Passed (needed passage in the answer, or correctly "nothing found") | 19 of 26 |
| Needed passage comes first, or correctly "nothing found" | 16 of 26 |
| Code questions among them: definition found / document found / caller listed | 2 of 2 / 1 of 1 / 2 of 2 |
| No answer in the project: engine said so | 5 of 7 |

Run once more after the accurate mode became the default (2026-12-13):

| | Before | Accurate mode on (default) |
|---|---|---|
| Passed | 19 of 26 | 19 of 26 |
| Right result comes first | 16 of 26 | **19 of 26** |
| Definition of a named code symbol comes first | 0 of 2 | 2 of 2 |
| No answer in the project: engine said so | 5 of 7 | 5 of 7 — **no gain** |
| Response time | 0.28 s | 2.2 s |

Reading: the better order is confirmed on questions the engine was not built on. The gain in recognising
questions without an answer (7 → 10 of 12 on the control questions) is **not** confirmed here: the two
blind questions that fail get a confident "yes" from the second model too. One correct answer got a
"doubtful" label (the passage is still returned, first).

A fix made for the control questions earlier also raised the blind result (13 → 16 of the first 20),
which is the evidence that it was a real improvement and not fitting.

### 5. Accurate mode

A second local AI model re-reads the best passages and re-orders them. Measured on the same 49 questions,
on a quiet machine:

| | Off | On, re-checks 20 passages | On, re-checks 10 passages (default) |
|---|---|---|---|
| Needed passage in the answer | 35 (71 %) | 39 (80 %) | 38 (78 %) |
| Needed passage comes first | 23 (47 %) | 32 (65 %) | 31 (63 %) |
| Response time | 0.25 s | 4.5 s | **2.4 s** |
| Target for response time | 2 s | 3 s — not met | 3 s — **met** |
| Memory while working | about 1 GB | about 2 GB | about 2 GB |

The table shows the measurement that led to the decision. Since then the engine also matches code names
written with a typo or partly, which added 2 questions: the current default finds 40 of the 49.

```mermaid
xychart-beta
    title "Accurate mode: needed passage comes first, % of 49 questions"
    x-axis ["Off, 0.25 s", "10 passages, 2.4 s", "20 passages, 4.5 s"]
    y-axis "%" 0 --> 100
    bar [47, 63, 65]
```

Reading: the mode puts the needed passage first much more often (23 → 31 or 32 of 49), which matters
when an agent reads only the top of an answer. Re-checking 10 passages instead of 20 keeps almost all of
that gain (one question less) and halves the time, which brings it inside the 3-second target. It is
still ten times slower than with the mode off, and adds about 1 GB of memory.

**What was tried to make it faster** (all on a quiet machine, one configuration at a time, each timed
twice):

| Re-checked passages / length of each | Response time | In the answer / comes first, of all 61 | Verdict |
|---|---|---|---|
| Mode off | 0.25 s | 42 / 30 | fastest; available per question |
| 20 / full | 4.4–4.6 s | 46 / 39 | best quality, too slow |
| 10 / full | 2.4 s | 45 / 38 | within 3 s, quality kept — **chosen as the default** |
| 5 / full | 1.3 s | 42 / 36 | faster, loses 3 found answers |
| 10 / half | 1.8 s | 42 / 31 | quality falls |
| 5 / half | 1.0 s | 42 / 32 | quality falls |

- The time is proportional to the amount of text the model reads (about 1 400 tokens per second); the
  graphics processor is already used.
- Server settings (more parallel slots, larger batches) gave no gain on a 12-question sample; four slots
  cost 0.7 GB more memory.
- Shortening the passages does not work: the model sees too little and orders worse than no re-check
  for ordinary questions (17–18 first of 28 against 19 with the mode off).
- The machine matters: with other programs running, the 20-passage mode took 9.2 s instead of 4.5 s.

**As a detector of questions that have no answer** (the model itself says "no" to every passage):
together with the current rule, 10 of 12 such questions are recognised instead of 7 — the same in every
configuration. Two stay undetected. One correct answer gets a "doubtful" label. Measured only; not
switched on.

The model file is `qwen3-reranker-0.6b-q8_0.gguf` from `ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF`, pinned
by version and checksum. It reproduces the example from the model's official description (score 7.68
against 7.625).

### 6. What it takes to run

| | Measured |
|---|---|
| Response time, default mode | 2.3 s on a quiet machine; 3.3 s measured on a busy one, expect up to 4–5 s under heavy load. 0.25 s with the accurate mode off |
| Memory, idle | about 0.15 GB (service and database) |
| Memory, while the meaning-search model is loaded | about 1 GB more; released after 15 minutes without questions |
| Memory, accurate mode | about 1 GB more |
| Disk | two model files of 639 MB each |
| First reading of the project | about 31 minutes, once, in the background |
| Network | only during installation; none while working |

### 7. When these numbers would be wrong

- **Small files.** If a project's documents are short, the saving shrinks: for a typical file here it is
  40 %, for 9 of 49 files there is none.
- **An agent that reads part of a file.** The "without" side assumes whole files. An agent that opens
  only a section would spend less than calculated.
- **An agent that has to search first.** The "without" side assumes the right file is already known.
  A real agent spends more — this would make the saving larger, not smaller.
- **Another project.** Everything was measured on one project with 61 and 26 questions. Groups of 2–3
  questions show a direction, not a rate.
- **What the agent does with the answer.** Measured: whether the needed passage is in the engine's
  answer. Not measured: whether the agent's final answer to its user is correct.

### 8. Open defects

- **Confident wrong answers** — the main one. For 2 of 12 control questions and 2 of 7 blind questions
  that have no answer in the project the engine returns a normal-looking answer without a warning
  (5 of 12 before the accurate mode; the blind figure did not improve). One rule to fix it was measured and
  rejected: it caught 2–3 of the 5 and put a false warning on 4–5 correct answers.
- **The default mode is ten times slower than before**: 2.3 s with the accurate mode on (decided
  2026-12-13 for the better order; target for this mode 3 s), against 0.25 s with it switched off
  (`--no-rerank`), which stays available per question.
- **Code names with a typo, written partly or with a module prefix** are now matched to the nearest name,
  and the answer says so (2 of 2; was 0 of 2). A product name that looks like a code name can pull an
  unrelated code name; it is labelled "nearest", not hidden.
- **A name taken from a library** (not defined in the project) used to show no list of users; it now
  says "not defined in this project; used in N places" and lists them. Left: names are matched across
  programming languages, so two different things with one name are counted together.
- **One very large document section** is cut into 114 pieces with the same heading and gets in the way
  of other answers.

### 8a. Session notes and the check for secrets (stage 5)

An agent can leave a short note for later sessions (at most 1 KB; kept 30 days unless pinned). Notes are
shown after the passages, marked as agent-written, and marked "possibly outdated" when the code they refer
to has changed. Looking them up adds 1–2 ms.

Before a note is stored it is checked for passwords, tokens and keys. This check was the hardest part of
the stage: an independent reviewer rejected it twice.

| Version of the check | Measured on | Fake secrets that got through | Honest notes wrongly refused |
|---|---|---|---|
| First | reviewer's first examples | 34 of 68 (50 %) | 12 of 35 (34 %) |
| Second | reviewer's second, fresh examples | 14.2 % | 3.6 % |
| Third | the same second examples (no longer fresh) | 3.1 % | 3.6 % |
| Third | reviewer's third, fresh examples | **17.9 %** (12.1 % without ten shapes that no check of this kind can catch) | **9.0 %** |
| Third + missing chat words added | the same third examples (no longer fresh) | 11.8 % (5.5 %) | 9.0 % |
| The same | reviewer's fourth, fresh examples | **22.9 %** (17.7 %) | **14.0 %** |
| Current: Russian words matched by stem | the same fourth examples (no longer fresh) | 20.4 % (15.1 %) | 14.0 % |

Reading, stated plainly. Four reviews, four sets of examples, each new when first used. On examples it has
never seen the check stopped 86 %, 82 % and 77 % of everyday ways of writing a secret into a note — about
8 of 10, 3 of 4 on the hardest set — and every time it did worse on new examples than on the ones it had
been built against. It wrongly refuses between 1 honest note in 11 and 1 in 7; that costs the author one
rewrite. Refused although honest: long opaque ids, links with an id in them, checksums written with
their algorithm, a test name whose file name contains "token" or "password".

Two thirds of what gets through is vocabulary: slang, typos and languages the check has no word for. The
rest is a secret that looks like an ordinary word or has no word like "password" near it; no check of this
kind catches those. So it is a safety net, not a guarantee: agents are told in the tool's description never
to put credentials in a note, and that rule — not the check — is what keeps secrets out.

### 8b. First trial with a real client (2026-12-13)

The first project connected the engine to Claude Code and ran two small comparisons. Report from the
project's side, with the project not named, and the figures per call: [`trials/2026-12-13-first-project/`](trials/2026-12-13-first-project/REPORT.md).

**What is now shown to work.** The tools `memory_search`, `memory_status` and `memory_remember` work from a
real client (Claude Code, through `bin/mem mcp`). A note was saved and found in a later search. The README's
steps matched the engine's behaviour. The engine's tests passed on the project's machine (511).

**Two comparisons, the same questions asked in a session without the engine (A: grep and reading line
ranges) and with it (B: `memory_search`), same model, one run each.**

| | Comparison 1: 8 questions | Comparison 2: 12 questions |
|---|---|---|
| Questions | 6 of 8 from the control questions the engine was built on | from the blind questions, answer key written before the run |
| Conditions | unequal: only A re-checked its answers | equal: both had to check every answer against the source once |
| Cost of the session (cache write ×1.25, cache read ×0.1, output ×5) | about −16 % as the project counted it; −11 % to −18 % on a recount, depending on whether the call that loads the tools is included | −31 % |
| Calls to the model | 4 → 2 | 12 → 6 |
| Context added by tool calls and their results | 20 080 → 14 693 tokens (−27 %) | 25 951 → 20 913 (−19 %) |
| Output tokens | −38 % (B's answers were also shorter) | −14 % |
| Time | 8 searches took about 34 s | 78 s → 89 s (+11 s) |
| Correct answers | mixed: B better on 1, A better on 3, 4 equal | A 11 of 12, B 12 of 12 |

Reading:

- **The calculated −80 % of section 2 was not confirmed.** A careful agent with grep and line ranges is
  already cheap; it does not read whole files. Observed: the session costs 16 % and 31 % less.
- **The saving comes from fewer calls to the model, not from less text.** In comparison 2, 84 % of the
  difference is cache reading: half as many calls, each re-reading about 84 000 tokens of fixed context.
  Less text and less output give only about 5 % of the cost. The session without the engine made one shell
  call per turn; the one with the engine made its searches in batches. An agent told to batch its greps was
  not measured, so part of the −31 % may be the agent's behaviour rather than the engine.
- **The engine is not faster.** Thirteen searches took about 45 s.
- **Accuracy.** In comparison 2 the one error of the session without the engine was a cross-language
  question (English question, Russian document) — what search by meaning is for. In comparison 1 the
  engine lost three questions: a truncated answer, an outdated section returned first, and a "who calls
  X" question where grep showed the call lines and the engine only the calling function's definition.
- **The "weak match" warning could not be relied on.** In comparison 2 it stood on four correct answers and
  was missing on one of the two questions without an answer; in the trial session it stood on a correct
  answer too.

How far these numbers go: one run of each session, so the spread between runs is unknown; 8 and 12
questions; the marking was not blind (in comparison 2 the key — file and section — was written in advance);
in comparison 1 the conditions were unequal and one wasted turn was left out of the count; these are
"find and answer" questions, while in ordinary work searching is only part of the cost; the code graph was
built on an older commit than the project's. **This is a direction, not proof.** The project's side
continues with a week of ordinary sessions with an optional rule.

Problems seen in this trial, as the project reported them — none is fixed yet:

1. The "weak match" warning is unreliable in both directions.
2. A long section is cut at the token budget without saying where the rest is (a checklist, the body of a
   decision). The session in comparison 2 also set small budgets itself (500 tokens in 10 of 13 calls).
3. "Who calls X" returns the definition of the calling function, not the lines of the calls; a call from a
   test script (`.mjs`) was not found.
4. A section of a document that a later decision contradicts is returned first with no warning.
5. The code graph was older than the project's current commit; the answer shows the graph's date but does
   not warn about the mismatch.
6. In Claude Code the MCP tools are loaded on first use, which costs one extra call to the model per
   session — a property of the client, not of the engine.

### 8c. Three-arm measurement (2026-12-13)

Section 8b left one doubt: was the halved number of calls the engine's doing, or the agent's habit? Nine
sessions settled it — grep as it comes, grep with an instruction to batch, and the engine, three runs each,
the same 12 questions, the same duty to check every answer against its source. Record:
[`trials/2026-12-13-first-project/MEASUREMENT-3.md`](trials/2026-12-13-first-project/MEASUREMENT-3.md).

| Mean of three runs (lowest – highest) | Grep as it comes | Grep in batches | Engine |
|---|---|---|---|
| Calls to the model | 10 (7–14) | 10 (9–11) | 5 (5–6) |
| Context added, tokens | 26 182 | 34 187 | 29 112 |
| Cost units | 199 332 (151 233–250 028) | 216 214 (201 349–226 884) | 149 519 (143 382–153 126) |
| Against grep as it comes | — | +8 % | **−25 %** |
| Correct, of 12 | 11, 11, 11 | 11, 11, 11 | 12, 12, 12 |
| Time | 56 s | 65 s | 75 s |

- The batching instruction did not help grep; the halved number of calls is the engine's.
- The engine does not reduce the text read (+11 %): the saving is fewer calls, each re-reading about
  84 700 tokens of fixed context, and shorter output.
- The engine's cost is steady (7 % between runs); grep's is not (65 %): its cheapest run equalled the engine.
- The one question grep missed in every run was a question in one language about a document in another.
- Limits: 12 "find and answer" questions, one project, three runs, accuracy judged by the person who ran it.

### 8d. How sure the match is — four states instead of one warning (2026-12-13)

The trial showed that the single "weak match" warning could not be relied on. Counted before any change, on
the control questions and on a new blind set of 24 questions written without running the engine:

| Before | Control (61) | New blind set (24) |
|---|---|---|
| Correct answers wrongly marked "weak match" | 6 of 40 | **9 of 13** |
| Questions without an answer marked "weak match" | 10 of 12 | 8 of 8 |

On the blind set more marks were false than true: an answer found by meaning — a question in another
language, or in other words than the document — shares no words with it and was always marked.

The mark came from two signals joined by "or": the question's words are not covered, or the second model
rates the best candidate low. They are now read separately, with no new threshold:

| State | When | The answer |
|---|---|---|
| nothing found | both signals low | says so, quotes nothing, names three nearest sections; about 300 tokens instead of 1 400 |
| weak match | the second model rates the best candidate low | as before |
| matched by meaning | words not covered, the second model rates it high | a normal answer with one line: check the passage |
| sure | neither | as before |

| After | Control (61) | New blind set (24) |
|---|---|---|
| Correct answers under "nothing found" or "weak match" | **0** of 40 | **0** of 13 |
| Correct answers with the "by meaning" line | 6 | 9 |
| Questions without an answer: nothing found / weak / by meaning / unmarked | 6 / 3 / 1 / 2 | 2 / 3 / 3 / 0 |

The numbers were predicted from the "before" count and the result matched them exactly, so the blind set
here checks that the code does what was intended; it did not judge the rule blind. The price is known: one
question without an answer on the control set and three on the blind set moved from "weak" to "by meaning",
so the control line "no answer: said so" is 9 of 12 (was 10). In return the two strong marks can be trusted.
Not solved: a wrong passage that the second model rates high (2 of 12 control questions) still looks like a
sure answer. Ranking is unchanged.

### 8e. Shorter answers that need no second read (2026-12-13)

Section 8c showed that the engine saved calls to the model but not text: its answers put as much into the
agent's context as grep did. Counted on the control questions before the change: the needed passage was the
first or second fragment in 48 of 52 found cases, yet the first quote was cut at 480 characters while
fragments 3–10 took most of the answer, and 145 tokens of every answer were a standing header.

The default answer is now laid out the other way round; ranking is untouched:

- the two best fragments are quoted generously (a whole checklist now arrives whole);
- fragments 3–7 are addresses only — file, lines, heading;
- the header is one line; every warning keeps a line of its own;
- for a question that names a code symbol, the code links come first, and "A calls B" gives the lines of
  the calls instead of the line where A is defined;
- one line names the sections next to the first fragment, one says how to dig deeper (read the lines,
  narrow to a folder, ask for the full layout).

| Control questions (61) | Before | After |
|---|---|---|
| Answer, tokens: median / largest | 1 366 / 1 499 | **709 / 1 322** |
| Header alone, tokens | 145 | 14 (47 with the outdated-graph warning) |
| Right passage in top 5 / first | 49 / 40 | 49 / 40 |
| Needed passage comes with a quote (49 answerable) | 40 | 38 (28 of them not cut) |
| "Nothing found" answer | about 1 400 | about 300 |

Against the lines set before the work: median at most 700 — missed by 9 tokens and left so rather than
trimmed to fit; needed passage quoted in at least 38 of 49 — met exactly; ranking unchanged — met. The old
layout stays available on request.

**In real sessions** (the engine arm of section 8c repeated, three runs): the text the engine adds to the
agent's context fell from 29 112 to 22 276 tokens (−23 %) and is now below grep's 26 182; correct answers
stayed 12 of 12. The cost of the session moved from −20 % to **−24 %** against grep (first call counted the
same way for all) — the line set in advance, a tenth cheaper than the engine before, was **not met**. About
72 % of such a session is the client's fixed context re-read on every call, the engine's text is about
17 %: shorter answers can move the total by a few per cent only. The engine's saving is the halved number
of calls; that did not change (5 against 10).

### 9. What will be measured next

1. Another way to catch questions without an answer: the second model does not catch the remaining ones.
2. Done: blind questions on the final version of this stage — 19 of 26 passed, all 19 first; unchanged by
   the later fixes of the stage.
3. Done (sections 8b, 8c): comparisons in real sessions, the last one with three runs per arm. Next: a week
   of ordinary agent sessions in the first project; and whether shorter answers cut the text read.
