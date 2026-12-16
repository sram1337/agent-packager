# Agent Packager

Package a coding agent with Microsoft Agent Package Manager (APM), then test whether the installed copy behaves like the original. Open this repo as an agent project or install its APM bundle and invoke `/agent-packager` in Pi. [The agent's workflow](skills/agent-packaging/SKILL.md) includes test design and qualitative review.

> Package the agent in my staging directory. Use the selected Pi sessions to design a replay. Preserve its helpers, test a fresh install against the original and tell me what changed.

## What it does

1. **Study real usage.** The inspector aggregates Pi JSONL by session, counting broad request types, tool families, errors and compaction. The agent reviews examples locally to distinguish important behaviors from incidental wording.
2. **Freeze the test.** The agent designs tasks and checks before seeing the copy run. Reserve one new scenario to test generalization. Keep private logs and test data out of the package.
3. **Package the agent.** An explicit file list feeds Microsoft APM. The same role supplies the named agent and a Pi prompt. Rebuilding checks the archive and per-file hashes. Dependencies and omissions are reported separately.
4. **Compare both sides.** Fresh Pi processes get the same tasks. A local observer checks that the requested role and task reached the provider request. Results show tools, elapsed time, errors, role retention and pass/fail by check. The agent explains differences and which tests are still missing.

## Try the example

Use Python 3.11+, Microsoft APM 0.42 on PATH and an authenticated Pi for the live portion. Run from this checkout with an unused output directory.

```sh
python skills/agent-packaging/scripts/pack.py build examples/word-count/package-plan.json --out dist
python skills/agent-packaging/scripts/pack.py verify examples/word-count/package-plan.json --out dist
```

Create a separate empty consumer project with this apm.yml and install the absolute path to the ZIP from that directory.

```yaml
name: test-consumer
version: 0.0.1
dependencies:
  apm: []
```

```sh
apm install --target pi --no-trust-bin /absolute/path/to/dist/copy-editor-0.1.0.zip
```

Return to this checkout. Review the fixture, installed files and Pi project trust before running the paired model test. These calls use your normal Pi account and environment.

```sh
python skills/agent-packaging/scripts/evaluate.py replay examples/word-count/suite.json examples/word-count /absolute/path/to/consumer --live > paired.json
```

The example checks whether both agents use the helper, count three words and update the answer to four after a correction. The report includes the model, timings, tool counts and check results. Keep it local unless reviewed.

## Evaluate another agent

```sh
python skills/agent-packaging/scripts/evaluate.py inspect /path/to/selected/*.jsonl > coverage.json
```

Use explicit filenames where your shell does not expand wildcards. Review the counts and turn the draft into a [suite](examples/word-count/suite.json). The draft intentionally has blank tasks. The agent supplies the scenarios and assertions using approved examples. The inspector uses English keyword hints and counts events across saved branches. A tool error is a lead for review, not proof of recovery.

Use [the example plan](examples/word-count/package-plan.json) to stage a reviewed file list. For the packager itself use [package-plan.json](package-plan.json). Only explicitly listed UTF-8 files under each skill plus a plain Markdown role are supported. Shared files outside a skill, binaries, executable bits, global extensions, runtime dependencies and credentials require separate handling. Path and text checks cannot guarantee absence of secrets.

## Interpret the results

A missing role marker on launch, missing task, model mismatch or incomplete turn invalidates the comparison. Check markers are substring tests. Tool argument matches show attempted use. Inspect actual outputs and validate domain invariants before claiming success. A later decline in `with_role` is evidence for review even when the output passes. The runner has no sandbox and inherits local Pi settings. Use separate, disposable fixture roots and verify that global tools did not mask a missing resource.

For tasks that edit files, compare the saved result against the requested change. Verify that unrelated content stayed intact and that a fresh session can reopen the result. Track changes to the agent implementation separately from packaging differences.

Run `python -m unittest discover -s tests -v` with the APM_CLI environment variable pointing at the APM executable for the full suite.
