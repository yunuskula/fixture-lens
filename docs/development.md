# Development provenance

The project was designed and implemented with AI assistance from OpenAI Codex. Codex read the supplied specification and engineering standards, authored code, tests, workflows and documentation, and ran the local test suite, installed-wheel demo and performance measurements. The acceptance fixtures and benchmark datasets are synthetic. The recorded local checks represent automated validation. Human review and hosted CI are separate steps.

## Reference projects

- `stateful-agent-bench` ties verification to known inputs and distinguishes verifier errors from candidate failures. Fixture Lens applies the same verification principle through deterministic fixture assertions, separate processing and gate exit statuses, and benchmark output equivalence checks. [Reference verifier](https://github.com/chipontix/stateful-agent-bench/blob/5024cb4311a4b01cbcff5fc1e3f2a5dbd220940a/bench/verify.py)
- `bug-hunts` checks expected outcomes on both sides of a change and preserves verification artifacts. Fixture Lens applies that pattern to revision comparisons, rollback checks, and traceable performance measurements. [Reference CI workflow](https://github.com/chipontix/bug-hunts/blob/90d688853d2593959ea3ad1d49f5d7e836b1116c/.github/workflows/ci.yml)

The references informed verification practices. Fixture Lens processes existing JUnit reports through its own parser, data model and statistical rules. No reference source code, cases or assets were incorporated.
