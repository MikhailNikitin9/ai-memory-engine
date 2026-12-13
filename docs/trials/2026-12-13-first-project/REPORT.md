# First trial with a real client — 2026-12-13

A report from the side of the first project that connected the engine. The project is not named and its
questions, answers and file names are left out on purpose: the raw session data stays with the project's
owner. What is kept here is what was checked, the measured figures and the problems seen.

Engine: the version of that day, before the changes the trial led to. Client: Claude Code (desktop app), model `claude-fable-5-2`. The project: 317
markdown files (143 marked as history), 5 012 sections, a code graph of about 42 000 nodes, 298 decisions.
Neither the engine's code nor its folder was changed during the trial.

## 1. What was checked against the README

| What | How | Result |
|---|---|---|
| Installation intact | `bin/mem setup --check` | hashes and both models pass their card checks |
| Service and database | `bin/mem status` | both up on 127.0.0.1, all four search legs available |
| Search from the command line | `bin/mem search "…"` | the needed decision came first, with files and lines |
| MCP over stdio, by hand | `initialize` + `tools/list` into `bin/mem mcp` | answers, three tools, protocol 2025-06-18 |
| MCP from a real client | `claude mcp add memory -- <engine>/bin/mem mcp` | connected; `memory_search`, `memory_status`, `memory_remember` work in new sessions |
| Control questions | `bin/mem eval` (61 questions) | top 5 — 50 of 61, top 1 — 41 of 61; the overall line is not passed because of "no answer": 10 of 12 against a line of 11 |
| The engine's tests | `uv run --frozen pytest -q` | 511 passed; they use a separate throw-away database |

No difference between the README and the engine's behaviour was found.

## 2. What the project added on its side

- `memory.toml` in the project root (the engine looks for it only there).
- A folder with the project's control questions and blind questions, and a short page on how to switch the
  engine on, check it and switch it off.
- A block in the project's agent rules. The rule is optional ("may", "if available"); the engine's answer
  is a pointer to be checked against the source, not a source itself.
- `.mcp.json` is in `.gitignore`: MCP is registered on each machine separately, because the path to the
  engine is absolute.

Switching off: `claude mcp remove memory`, comment the rule block out, `bin/down`.

## 3. A trial session (7 questions)

- For 5 questions about the project the needed passage was first or second, with file and lines.
- An answer took 1.9–2.9 s; almost all of it is the reranker (1.7–2.4 s).
- For two questions that have no answer in the project the header said "weak match … treat as guesses",
  but five passages were returned all the same, and for one of them the first passage looked like an answer.
- The same "weak match" warning stood on a question whose answer was correct and first.
- `memory_remember` saved a note (it expires in 30 days); a later search showed it in the notes block.

## 4. Comparison 1 — 8 questions

Two new sessions in the project folder, the same model. A — without the engine (grep and reading line
ranges through the shell). B — `memory_search` for every question.

| | A — without the engine | B — with the engine |
|---|---|---|
| Context added by tool calls and their results | 20 080 tokens | 14 693 tokens (−27 %) |
| Calls to the model | 4 | 2 (3 in a clean run: the client loads MCP tools on first use, which takes one call) |
| Output tokens | 5 299 | 3 288 (−38 %) |
| Tool calls | 3 shell | 8 `memory_search` |
| Size of tool results | 39 688 characters | 29 105 characters |
| Time of the eight searches | — | about 34 s |

- The client's fixed context at the start is about 83 300 tokens in both sessions; the engine does not
  change it.
- Counted as cost (cache write ×1.25, cache read ×0.1, output ×5) the session with the engine is about
  16 % cheaper.
- The −80 % calculated in the README was not confirmed: a careful agent with grep and line ranges is
  already cheap.
- B's output is shorter partly because its answers were less detailed.

Accuracy, question by question:

| Question | More accurate | Why |
|---|---|---|
| 1. Why a setting has its current value | B | A, from one grep line, reported a change as already applied in production; the section heading says it is not. The engine kept the heading trail |
| 2. How a time limit works | A | more detail; B got the body of the decision cut short and marked "weak match" |
| 3. Rules of a workflow | A | the engine returned first a section that later decisions and the current practice contradict |
| 4. A checklist | equal | B found the right checklist, but its second half was cut by the token budget; A did not find it |
| 5. Who calls a function | A | grep: four call lines and a test script; the engine: only the definition line of the wrapping function |
| 6–8 | equal | — |

Limits of this comparison: one run; no answers written in advance, the marking was not blind; conditions
unequal — B was told to open files only when needed and did not re-check its answers, A did; B's prompt had
a placeholder instead of the questions, and the turn it spent finding them is left out of the count; six of
the eight questions come from the control questions the engine was built on.

## 5. Comparison 2 — 12 questions

Two new sessions started at the same moment, the same model, one run each. 12 questions from the project's
blind set; the answer key (file and section) was written before the run. Equal conditions: both sessions
had to check every answer once against the lines of the source.

| | A — without the engine | B — with the engine | Difference |
|---|---|---|---|
| Calls to the model | 12 | 6 | −50 % |
| Context added by tool calls and their results | 25 951 tokens | 20 913 tokens | −19 % |
| Output tokens | 7 655 | 6 599 | −14 % |
| Input processed in all (almost all read from cache) | 1 201 744 | 580 976 | −52 % |
| Cost in units (cache write ×1.25, cache read ×0.1, output ×5) | 239 195 | 166 098 | −31 % |
| Tool calls | 10 shell | 13 `memory_search`, 11 line reads, 1 grep, 1 tool load | — |
| Size of tool results | 44 896 characters | 33 548 characters | −25 % |
| Time of the session | 78 s | 89 s | +11 s |

- Fixed context at the start: about 84 700 tokens in both sessions.
- The saving comes mainly from the number of calls to the model, not from the amount of text: every call
  reads the whole context again. The engine answers all questions in one batch of tool calls; grep needs
  several rounds.
- Session B chose small answer budgets itself: 500 tokens in 10 calls, 400 in two, 1 500 in one.
- The engine is not faster: 13 searches took about 45 s.

Accuracy against the key:

| Kind of question | Questions | A | B |
|---|---|---|---|
| In words | 4 | 4 | 4 |
| Cross-language | 4 | 3 (one more correct but incomplete) | 4 |
| Code name | 1 | 1 | 1 |
| Who calls | 1 | 1 (saw the call line) | 1 (confirmed by the graph only) |
| No answer in the project | 2 | 2 | 2 (one re-checked with grep) |
| All | 12 | 11 | 12 |

A's one error was a cross-language question: it answered "the reason is not written down in the project",
while it is written down and a word search did not find it.

The "weak match" warning in this run: it stood on four questions whose first result was correct; it stood,
rightly, on one question without an answer; it was missing on the other question without an answer, where
the engine returned an ordinary passage as a normal answer.

Limits of this comparison: one run of each session, the spread between runs is not measured; the marking
was done by the person who prepared the test, though the key was fixed in advance; these are "find and
answer" questions — in ordinary work searching is only part of the cost; the code graph was built on an
older commit than the project's current one.

## 6. Problems of the engine seen in the trial

1. **"Weak match" is unreliable in both directions.** It stands on questions without an answer while
   passages are still returned and the first looks like an answer; it stands on correct answers; once it
   was missing where it was needed. An agent cannot tell "not in the project" from "check this".
2. **Cut at the token budget.** A long section is cut in the middle (a checklist, the body of a decision);
   the agent gets half a list and may not notice. Wanted: an explicit "cut, the rest is in lines X–Y".
3. **"Who calls X".** The graph gave the definition line of the calling function, not the lines of the
   calls; a call from a test script was not found.
4. **An outdated section is returned with confidence.** A section that a later entry of the decision log
   contradicts comes first with no reservation. The engine has dates and statuses of decisions but no link
   "section ↔ later decision on the same subject".
5. **The graph lags behind the current commit.** The answer shows the graph's date but does not warn that
   the commit differs.
6. **Tools loaded on first use in the client.** In Claude Code the first call of an MCP tool in a session
   costs one extra call to the model. A property of the client, not of the engine, but it eats part of the
   gain on short tasks.

## 7. What is shown, what is not

- **Shown:** MCP works from a real client; notes are saved and found; the README matches the behaviour.
- **Not shown:** a saving in day-to-day work. Two comparisons of one run each gave −16 % and −31 % of the
  session's cost on "find and answer" questions — a direction, not proof. Next on the project's side: a
  week of ordinary sessions with the optional rule.

Figures per call to the model: [`usage.txt`](usage.txt).
