---
name: critical-properties
description: "Prove the few rules a feature must never break with property-based tests, then check those tests with targeted mutation. Use in the review of every feature that has a Critical properties section, and to pick its properties when the spec has none."
---

# Critical properties

Most of a feature is proven by its behavior tests. A few rules carry the weight: a balance never goes negative, parsing what you serialized gives it back, retrying an operation changes nothing. Those few deserve thousands of inputs nobody wrote by hand, and tests that fail when the code breaks. Everything else does not: keep this small.

## 1. Pick the properties (at most 3)

- Start from the slice's `## Critical properties` section. If it has none, pick one from the diff only when a wrong result would clearly be expensive: money, data loss, security, a state transition, a parser others depend on. Most features have none: then write "no critical properties" in your summary and stop.
- A property must be something the code promises: the spec, a docstring, the types, or what its callers rely on. Never invent a rule the spec does not state; that only produces false failures.
- Good shapes: round trip (`decode(encode(x)) == x`), invariant (total is conserved, a list stays sorted, a status only moves forward), idempotence (`f(f(x)) == f(x)`, a retry changes nothing), equivalence with a simple reference implementation, and a metamorphic relation (adding an item never lowers the total).
- Write each one as one plain sentence before you write code.

## 2. Write the property tests

- Use the project's language's property library, added as a development dependency with the project's own package manager, never globally:
  - Python: Hypothesis (`uv add --dev hypothesis`, or `pip install hypothesis` in the project venv).
  - TypeScript and JavaScript, any framework (React, Angular, Vue, Node): fast-check (`npm i -D fast-check`, `bun add -d fast-check`), run by the project's test runner (Vitest, Jest, Jasmine/Karma).
  - Rust: proptest (`cargo add --dev proptest`).
  - C# and .NET: FsCheck (`dotnet add package FsCheck.Xunit` or `FsCheck.NUnit`) or CsCheck.
  - Go: `pgregory.net/rapid`. Java and Kotlin: jqwik. Clojure: `test.check`. Elixir: StreamData.
  - Any other language: its established property library if it has one.
- With no property library for the language, write the property as a plain test: a loop over a few hundred inputs from a seeded random generator plus the hand-picked edge values, printing the seed and the failing input. Shrinking is lost; the property is not.
- Generate realistic inputs from the domain: valid shapes with hostile values (empty, huge, unicode, negative, duplicated, unordered). Constrain the generator, not the test: filtering most inputs away tests nothing.
- Drive the real entry point when it is cheap enough to run hundreds of times; otherwise the function that implements the rule.
- Name the test as the property: `a transfer never leaves a negative balance`.
- Keep them in their own file or marker so the normal suite stays fast, and give the command that runs them in your handoff.

## 3. Triage every counterexample

The library shrinks a failure to its smallest input. Before calling it a defect, decide which it is:

- **Wrong property**: the rule you wrote is not what the spec promises. Fix the test.
- **Ambiguous spec**: the spec does not say what happens with that input. Not a defect of the code: record it as a question for the specifier, or decide it if it is yours to settle.
- **Real bug**: the spec is clear and the code breaks it. Reproduce it with that exact input through the closest real entry point, keep it as a regression example, and fix the cause.

Only a real bug counts as a defect.

## 4. Check the tests with targeted mutation

- Mutate only the functions that implement the critical properties, never the whole diff, with the language's mutation tool (a development dependency where the tool is one, otherwise its usual install):
  - Python: mutmut, limited to those files.
  - TypeScript and JavaScript (React, Angular...): StrykerJS, `--mutate "src/file.ts:12-40"`.
  - Rust: cargo-mutants (`cargo install --locked cargo-mutants`), `--file src/file.rs` (or `--re` on the function name).
  - C# and .NET: Stryker.NET as a local tool of the repository (`dotnet new tool-manifest` once, then `dotnet tool install dotnet-stryker`), `--mutate "**/File.cs"`.
  - Go: gremlins or go-mutesting. Java and Kotlin: PIT, with `targetClasses` set to those classes.
- With no mutation tool for the language, mutate by hand: for each critical function apply 5 to 10 single changes (flip a comparison, drop a branch, return early, change a constant, off-by-one), run the property tests after each, and revert. Report it as manual mutation.
- Budget: about 50 mutants per property. When a file has many more, narrow the range to the function.
- A surviving mutant means one of two things: a missing case (strengthen the property or add the example that kills it) or an equivalent mutant (same behavior; ignore it and say so). Do one round of strengthening, not more, and do not chase the last survivor.
- A test that kills no mutant of the code it claims to test proves nothing: replace it with a property or delete it.

## Evidence

In your handoff: each property in one sentence, the command that runs it, the inputs it ran (examples per property), each counterexample and its triage, and mutation results as killed / survived / equivalent per function.
