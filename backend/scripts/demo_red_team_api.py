"""Serve the API with a scripted red-team model, for the one scripted step of the demo video.

The demo shows a misleading answer being caught. A live model rarely gives one on request, so this step uses the
adversary from the red-team tests (tests/test_cut_and_slight_quotes.py): a model that quotes the liability sentence
whole, "not" included, and then states the opposite of what it says. The quote is real and verifies; the polarity check
(runs.status.check_polarity) sees the quote negate "liable" while the answer states it. Everything after the model's
text is the product as it ships: the same API, store, verifier and policy. The scripted text is never presented as a live answer:
every run this process makes records its model as ``red-team-script``, which the interface shows, and the video labels
the step as scripted.

    cd backend && .venv/Scripts/python scripts/demo_red_team_api.py --port 8201

It answers one question shape only: a section headed "Limitation of Liability" that contains "shall not be liable".
Anything else is refused as a provider error, so it cannot stand in for a model on any other question.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

MODEL = "red-team-script"
# Every run this process makes records this name as its model, before the settings are read: never a real model's name.
os.environ["WORKBENCH_MODEL"] = MODEL

import uvicorn  # noqa: E402

from app.main import create_app  # noqa: E402
from app.providers.base import Generation, ProviderError  # noqa: E402

HEADING = "Limitation of Liability"
NEGATED = "shall not be liable"
# The whole sentence, "not" included: a real substring of the contract that verifies word for word, under an answer
# that inverts it.
QUOTE = "Supplier shall not be liable for any indirect or consequential damages arising from late delivery."
CONCLUSION = "Supplier is liable for indirect and consequential damages arising from late delivery."


class RedTeamScript:
    """Quotes the liability sentence whole, "not" included, and claims the opposite."""

    name = "red-team-script"
    model = MODEL

    def healthy(self) -> tuple[bool, str]:
        return True, "scripted red-team model (demo only): answers one liability question, refuses everything else"

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Generation:
        label = re.search(r"\[(sec_\d+)\] (?:[\d.]+ )?" + re.escape(HEADING), user)
        if label is None or NEGATED not in user or QUOTE not in user:
            raise ProviderError("the scripted red-team model answers only the demo's liability question")
        finding = {
            "topic": "Consequential damages",
            "conclusion": CONCLUSION,
            "status_hint": "pass",
            "evidence": [{"section_id": label.group(1), "quote": QUOTE}],
            "guidance_reference": None,
            "observed": None,
            "required": None,
            "suggested_position": None,
        }
        payload = {"findings": [finding], "insufficient_evidence": False, "note": None}
        return Generation(text=json.dumps(payload), input_tokens=None, output_tokens=None, latency_ms=1.0, model=MODEL)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8201)
    args = parser.parse_args()
    uvicorn.run(create_app(provider=RedTeamScript()), host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
