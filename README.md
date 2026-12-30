# AIOS Project Memory SDK

A small, provider-independent Python library and CLI for preserving explicit project
checkpoints across AI-assisted development sessions. It is an independent project,
not the proprietary AIOS workspace or any other commercial product.

**Status:** 0.1.0 early development, intended for an MIT-licensed open-source release
after approval. No public release or package registry publication has occurred.

## Why

A new conversation should be able to retrieve the latest completed step, pending
work, decisions, and evidence without scanning an entire repository. This SDK
stores an explicit JSON state per project, with revision history and optional small
binary attachments, entirely on the user's machine. It does not read chat history,
call AI providers, orchestrate agents, or sync to cloud services automatically.

## Quick start

Python 3.10+; no runtime dependencies. From the source directory:

```bash
python -m aios_memory --help
python -m unittest discover -s tests -v
```

Optional install: `python -m pip install .` (the local build requires setuptools).

```python
from aios_memory import Memory

with Memory("project.db") as memory:
    saved = memory.checkpoint("demo", {
        "completed": ["Created a prototype"],
        "next": "Run the review",
        "blockers": [],
        "source_ref": "example-commit"
    }, expected_revision=0, attachments={"evidence.txt": b"example test output"})
    print(saved["revision"])
    print(memory.latest("demo")["payload"]["state"])
    backup = memory.export()

with Memory("recovered.db") as recovered:
    recovered.restore(backup)
    assert recovered.attachment("demo", 1, "evidence.txt") == b"example test output"
```

Run the example only with new, empty databases. For subsequent checkpoints, use
the latest revision as `expected_revision`; a stale revision raises
`ConflictError` instead of silently overwriting another writer.

## CLI

```bash
python -m aios_memory --db project.db checkpoint demo --expected 0 --state examples/state.json
python -m aios_memory --db project.db latest demo
python -m aios_memory --db project.db history demo
python -m aios_memory --db project.db verify
python -m aios_memory --db project.db export backup.json
python -m aios_memory --db recovered.db restore backup.json
```

The CLI does not overwrite an existing backup file. Restore requires an empty
target. The Python API accepts explicit attachments (8 MiB each, 16 MiB total);
the CLI currently accepts JSON state only. The format is versioned JSON and
supports Unicode. Project identifiers and attachment names are 1–128 ASCII
letters, digits, dots, underscores, or hyphens, starting with a letter or digit.
The exported backup is limited to 128 MiB.

## Design and trust limits

- SQLite transactions serialize writes, and expected revisions prevent lost updates.
- SHA-256 chains detect ordinary corruption and missing intermediate records.
  Attachment bytes have individual checksums.
- Checksums are **not** signatures, encryption or proof of authenticity. Anyone
  with write access can rewrite the entire history or truncate its tail; keep
  independent trusted backup hashes if this matters.
- Files are plain local data; use OS access controls and appropriate encryption.
  Never include credentials, private keys or personal data unnecessarily.
- This SDK has no authentication layer, remote API, automatic capture or cloud connector.
  Do not expose its database to untrusted writers. Users control what is saved.
- History is verified on every read/write. This is a deliberately simple design for
  small projects, not a large-scale event store. No automatic retention or deletion.
- Use one Memory instance per thread or process. Store a database on a local
  filesystem that supports SQLite locking, not a synced network filesystem.
- Export copies the entire verified history; restore is transactional.
  Keep backup files private and test restoration before relying on them.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report issues with synthetic examples,
expected behavior and Python version. Do not disclose secrets in reports.
See [LICENSE](LICENSE) for licensing.
