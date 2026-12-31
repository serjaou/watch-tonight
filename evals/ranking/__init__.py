"""Ranking eval (feat-022, `docs/specs/22-ranking-evals.md`).

Measures step 4's order (`domain/ranking.py`) against relevance labels from an LLM judge
that the owner checks on about 50 pairs. On demand only: it needs the cloud database and
the OpenAI key (`uv run poe eval-ranking`).
"""
