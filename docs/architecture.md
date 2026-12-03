# Architecture

```text
JUnit files -> Expat event reader -> bounded observation batches
                                        |
                                        v
                               SQLite run transaction
                                        |
                                        v
                       ordered rows -> test profiles -> reports
                                            |
                            baseline/candidate merge
```

## Input and identity

The CLI accepts regular file paths. The reader handles `testsuites` and `testsuite` roots, nested suites, namespace-qualified tags, optional class names, parameterized names, optional durations and the direct terminal elements `failure`, `error` and `skipped`. JUnit has multiple dialects. The reader uses actual testcase elements, ignoring declared suite counts, properties, stdout, stderr and failure messages. Unknown outcome extensions are ignored. Maven Surefire retry markers `flakyFailure`, `flakyError`, `rerunFailure` and `rerunError` are counted separately. Multiple different terminal tags in one testcase are rejected.

Identity is a JSON-encoded tuple of suite ancestry, class name and testcase name. Delimiters inside source names cannot create collisions. Use a stable CI scope to isolate environments. A rename appears as removal and addition. If the producer omits class/suite names and repeats the same testcase name, Fixture Lens can only group by the identity it received.

Limits apply per ingest across shards, with defaults of 256 MiB of XML, two million testcase elements, depth 64, and 128 files. There is a 1 KiB UTF-8 limit for each identity field and a 1 MiB buffer limit for pending XML markup at chunk boundaries. DTD processing is prohibited, including when the input uses UTF-16. The parser does not open external entities or interpret XML output as code. Report names and test names may still contain sensitive data. Use trusted producer scopes and share reports only with the intended audience. The database path and its parent directory must be trusted and writable by the user.

## Storage and consistency

`runs` has a unique `(scope, run_id)` key and an indexed revision/receipt order. The `observations` table has a composite key `(run, test_key)` and records terminal case counts, retry marker counts, and timed passing case count and sum. Repeated identity rows in a run are combined, so reruns within a single invocation cannot inflate the independent-run count.

The complete ingest, including schema creation when needed, uses `BEGIN IMMEDIATE` and one commit. A SHA-256 digest of each raw shard is computed while reading it. The ordered set of shard digests produces a run fingerprint independent of input-file order. An identical replay returns `duplicate`. Reuse of the same ID with changed bytes or revision fails. Identical shards within a single ingest are rejected and the whole ingest rolls back. Correct a conflicting invocation by supplying a new run ID.

SQLite serializes concurrent writers, including first use. The lock wait defaults to five seconds and is configurable. On `database_busy`, retry the same operation using the same run ID after the other operation has finished. Run reports use a read-only transaction for consistent counts and observations. The database stores an application ID and a schema version. Unsupported versions and unrelated databases fail closed. The schema is version 1 and has no migrations yet.

## Performance

The parser reads 64 KiB at a time and emits completed testcase records. Its working set is governed by parse depth, the largest pending markup token, and a 1,024-row insertion batch. Expat also tracks distinct XML names within a document, so documents with high markup-name cardinality can use more memory. The revision query can use temporary disk for sorting by identity and run order. Python folds one identity at a time, and comparison merges two ordered profile iterators. JSON and HTML writers consume one result at a time and keep small summary counters. File outputs use atomic replacement. Standard output is streamed and can contain a partial document if its writer or the pipeline fails midway.

SQLite database and temporary sort space grow with history size. Reports can also be large. HTML generation streams, while a browser must build a DOM for its entire table. Prefer JSON for downstream processing of very large runs. No retention, server mode or automatic history merging is provided.

## Decisions

| Context | Alternatives | Decision and cost | Revisit when |
| --- | --- | --- | --- |
| XML reports vary in size and dialect | Parse a full tree, stream with third-party XML APIs | Use standard-library Expat events, shared limits and explicit JUnit interpretation. The state machine needs targeted dialect tests. | Additional dialects require structured payloads or compatibility cannot be expressed cleanly. |
| History must survive separate CLI invocations | JSON logs, server database, SQLite WAL | Use SQLite with rollback journaling and immediate write transactions. This keeps a closed database artifact portable and enforces one writer. Large readers can delay writer commit. | Concurrent write/read workloads exceed the documented lock budget. |
| CI must distinguish reruns from independent evidence | Count testcase rows, count retry markers as separate runs | Give one vote per decisive run and report retry and ambiguous-run evidence separately. The method requires the caller to model execution IDs correctly. | The same test's attempts can be modeled consistently across producer dialects. |
| CI artifacts should render offline | SPA, external chart libraries, HTML and JSON | Stream static HTML with native tables and `meter` summaries and versioned JSON. Huge HTML tables still consume browser memory. | Users need interactive filtering of large multidimensional reports. |
