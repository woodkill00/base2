# Feature 127: CI evidence coverage

A user can tell which Base2 check ran, failed, skipped or never started, and which evidence survived, without treating a green workflow or missing report as proof a test ran.

- Each workflow/job records exact run and attempt identity and status. Show producer logs and retained artifacts independently.
- Preserve actionable bounded evidence for test and security failures. Keep raw credentials and untrusted prose out of public summaries.
- Distinguish missing expected evidence, expired evidence, failed metadata lookup, and evidence that was not applicable.
- Preserve historical attempts without attributing another attempt's files to this one.
- Existing build, security and merge rules remain unchanged; no automated repair or live probe is enabled.
