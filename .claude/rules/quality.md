---
paths:
  - "issue-flow/**"
  - "statusline-spark/**"
  - "scripts/**"
  - "evals/**"
---

# Quality rules — reviewed per rule, pass or fail

- No try/catch that only rethrows, or logs and continues.
- No defensive casts or null checks against states the types already exclude.
- No abstraction with a single caller; inline it until a second caller exists.
- No configuration for a value nothing varies.
- No dead code and no commented-out code.
- A comment states what the code cannot; delete comments that restate the code.
- When a change adds a rule or a refusal, search all skill, agent and reference files for the older rules that it touches. Change each one, or state the exception there.
