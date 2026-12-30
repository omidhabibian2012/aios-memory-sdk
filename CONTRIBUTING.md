# Contributing

Use Python 3.10 or newer. The core has no external runtime dependencies.
Run `python -m unittest discover -s tests -v` before proposing changes.
Add a focused regression test for each behavior change. Keep backup compatibility
explicit; never silently overwrite or drop checkpoints. Use synthetic data only.
For suspected security issues, contact the maintainer privately rather than posting
credentials or vulnerable personal data. No public issue tracker is open yet.
