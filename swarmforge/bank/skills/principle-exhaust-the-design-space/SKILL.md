---
name: principle-exhaust-the-design-space
description: "Apply when facing a novel UI interaction or architectural decision with no precedent in the codebase. Build 2-3 competing prototypes and compare side by side before committing."
---

# Exhaust the Design Space

The first idea is rarely the best one. When a decision has no precedent in the codebase, compare real alternatives before settling it. This covers a new UI interaction, an architectural decision, and product design where the user experience depends on feel rather than logic.

If the codebase already does something similar, follow it and skip this.

## During the interview

1. Build 2 or 3 prototypes that differ in approach, not in details. Use the cheapest form that lets the user judge: a text mockup or diagram for layout or structure, a small runnable page or script for anything that depends on feel or behavior.
2. Present them side by side with the trade-off of each and your recommendation.
3. Ask the user to choose, as one interview question, and wait.
4. Record the choice and why the others lost in `decisions.md`, then describe the chosen behavior exactly in the spec.

Prototypes are throwaway: they live in `.swarmforge/prototypes/<name>/`, are never committed and never become production code. Use only what is already available locally.
