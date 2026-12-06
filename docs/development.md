# Development provenance

The project was designed and implemented with AI assistance from OpenAI Codex. Codex read the supplied specification and engineering standards, authored code, tests, workflows and documentation, and ran the local test suite, installed-wheel demo and performance measurements. The acceptance fixtures and benchmark datasets are synthetic. The recorded local checks represent automated validation. Human review and hosted CI are separate steps.

## Evidence

OpenAI Codex added the exact transition-count benchmark check and a regression test that transfers a result between categories while preserving the row count. The original timing samples remain the evidence for the published performance table.

Deterministic fixtures exercise the parser, storage and analysis layers. CI preserves the generated reports alongside the test results. The recorded benchmark checks output equivalence before comparing parser memory use. [CI workflow](../.github/workflows/ci.yml) · [Benchmark method](benchmark.md)
