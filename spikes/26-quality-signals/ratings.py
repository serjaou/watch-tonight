"""feat-026 spike Q4: score the owner's answers in rating_sheet.md against rating_key.json.

THROWAWAY. Run after the owner fills the "Answer" column (y / n / ?). For each sample group:
yes / no / unsure counts and the share of "yes" among the films answered. The spike's target
(agent's proposal, owner may change it): >= 80% yes on films a gate adds, mostly "no" on films
just below its thresholds.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/ratings.py
Writes ratings_report.json.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

ROW = re.compile(r"^\|\s*(\d+)\s*\|.*\|\s*([^|]*?)\s*\|\s*$")
# The owner answered with Markdown checkboxes (2026-12-17): ticked = yes, empty = no ("skip").
NORMAL = {"y": "yes", "yes": "yes", "n": "no", "no": "no", "?": "unsure", "u": "unsure",
          "[x]": "yes", "[ ]": "no"}  # fmt: skip


def main() -> None:
    answers: dict[int, str] = {}
    for line in (SPIKE_DIR / "rating_sheet.md").read_text("utf-8").split("\n"):
        if m := ROW.match(line):
            answers[int(m.group(1))] = NORMAL.get(m.group(2).strip().lower(), "blank")
    key = json.loads((SPIKE_DIR / "rating_key.json").read_text("utf-8"))
    groups: dict[str, dict[str, Any]] = {}
    for k in key:
        g = groups.setdefault(
            k["group"], {"yes": 0, "no": 0, "unsure": 0, "blank": 0, "no_list": []}
        )
        a = answers.get(k["n"], "blank")
        g[a] += 1
        if a == "no":
            g["no_list"].append(f"{k['title']} ({k['year']})")
    for g in groups.values():
        answered = g["yes"] + g["no"]
        g["yes_share_of_yes_or_no"] = f"{g['yes'] / answered:.0%}" if answered else None
    out = {"films": len(key), "answered": sum(1 for a in answers.values() if a != "blank"),
           "groups": groups}  # fmt: skip
    (SPIKE_DIR / "ratings_report.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
