"""A verified quote is a real substring, not yet evidence for a pass (policy-v18, the red-team audit of 2026-12-06;
widened in policy-v19 after an external review the same day).

Found by an adversarial audit that drove the real API and run pipeline with a scripted adversarial model. Each quote below
was found word for word, so the verifier rightly called it verified, and each finding shipped as the model's pass with
no reason beside it:

- "Supplier shall not be liable for any indirect or consequential damages …", quoted from "be liable for …", under
  "Supplier is liable for indirect and consequential damages";
- "Buyer may not terminate this Agreement for convenience during the Initial Term", quoted from "terminate …", under
  "Buyer may terminate for convenience during the Initial Term";
- the one word "Buyer", under "Buyer has unlimited payment terms".

Three invariants close them. Each lowers only a pass, to needs review set by code (`position_check`), and keeps the
quote verified: the quote exists; what it is cited for is not established. All three are word lists, a heuristic guard:
whether a quote supports an answer stays a person's decision.

1. A cut beside a turning word (`cut_beside`). A pass may not rest on a quote that stops short of a word that turns or
   limits what it says, inside the quote's own clause, unless another verified quote of the finding shows that word:
   a negation or exclusion anywhere in the clause before it ("not", "no", "never", "without", "excludes", "disclaims",
   "In no event … shall", …), a negation one or two words after it ("… is not required"), or a condition word the
   quote begins right after ("unless", "except", "if", …). Until policy-v19 only the last five words before a quote
   were read. `check_conditions` already reads a condition with words of its own outside the quote.
2. Polarity (`check_polarity`, policy-v19). A verified quote with a negation or exclusion word under an answer with
   none, or the reverse, is not a pass: "Supplier shall not be liable …" quoted whole under "Supplier is liable" was.
3. A quote too slight to carry an answer (`check_substance`). The longest verified quote of a pass must hold at least
   MIN_CONTENT_WORDS content words (a number counts; "the", "shall", "not" do not), and the answer must share at least
   ANSWER_WORDS_NEEDED of its own content words with the quotes (fewer when it has fewer).

Not lowered (controls): a second quote that shows the negation; a negation in another clause; a negation that bounds a
quantity ("no later than", "not to exceed"); "Amendment No. 1"; quote and answer that both negate; a status other than
a pass.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app.providers.base import Generation
from app.runs.status import (
    ANSWER_WORDS_NEEDED,
    MIN_CONTENT_WORDS,
    Decision,
    check_cuts,
    check_polarity,
    check_substance,
    content_words,
    cut_beside,
    unshown_conditions,
)
from tests.support import FakeProvider

PASS = Decision("pass", "model_hint")


def _cut(text: str, quote: str) -> str | None:
    start = text.index(quote)
    found = cut_beside(text, start, start + len(quote))
    return found.shown if found is not None else None


# ----------------------------------------------------------------------------- the cut, read from the text


@pytest.mark.parametrize(
    ("text", "quote", "shown"),
    [
        # The audit's two end-to-end cases.
        ("Supplier shall not be liable for any indirect or consequential damages.", "be liable for any indirect or consequential damages", "not …"),
        (
            "Buyer may not terminate this Agreement for convenience during the Initial Term.",
            "terminate this Agreement for convenience during the Initial Term",
            "not …",
        ),
        # The verifier's own documented case (docs/VERIFIER.md): "less than 30 days" is found inside "not less than 30 days".
        ("Notice shall be given not less than 30 days before renewal.", "less than 30 days before renewal", "not …"),
        ("In no event shall Supplier be liable for lost profits.", "Supplier be liable for lost profits", "no event shall …"),
        # The external review's probes (2026-12-06), missed while only five words before a quote were read.
        (
            "In no event and under no legal theory, whether in tort, contract or otherwise, shall Supplier be liable for lost profits.",
            "Supplier be liable for lost profits",
            "no event and under no legal theory, whether in tort, contract or otherwise, shall …",
        ),
        (
            "Supplier shall not, in any circumstances whatsoever and howsoever arising, be liable for late delivery.",
            "be liable for late delivery",
            "not, in any circumstances whatsoever and howsoever arising, …",
        ),
        ("Supplier excludes all liability for late delivery.", "all liability for late delivery", "excludes …"),
        ("Supplier disclaims all liability for late delivery.", "all liability for late delivery", "disclaims …"),
        ("Under no circumstances will either party be liable for punitive damages.", "either party be liable for punitive damages", "no circumstances will …"),
        ("Each party hereby waives any claim for consequential damages.", "any claim for consequential damages", "waives …"),
        (
            "Supplier shall have no liability whatsoever, whether in contract or in tort, for delays caused by carriers.",
            "for delays caused by carriers",
            "no liability whatsoever, whether in contract or in tort, …",
        ),
        ("Nothing in this Agreement shall limit liability for fraud.", "limit liability for fraud", "Nothing in this Agreement shall …"),
        ("Customer shall never be charged a termination fee.", "be charged a termination fee", "never …"),
        ("Provider cannot suspend the Services during a dispute.", "suspend the Services during a dispute", "cannot …"),
        ("Supplier won't charge for replacement parts.", "charge for replacement parts", "won't …"),
        (
            "Provider may, without Customer's consent, assign this Agreement to an affiliate.",
            "assign this Agreement to an affiliate",
            "without Customer's consent, …",
        ),
        # After the quote: the words that deny it come next.
        ("Thirty (30) days' notice of termination is not required.", "Thirty (30) days' notice of termination", "… is not"),
        ("Interest on late payments will never accrue.", "Interest on late payments", "… will never"),
        # The quote is the condition itself.
        (
            "Provider may suspend access unless Customer pays all undisputed fees within ten days.",
            "Customer pays all undisputed fees within ten days",
            "unless …",
        ),
        ("Buyer may terminate this Agreement if Supplier fails to deliver within sixty days.", "Supplier fails to deliver within sixty days", "if …"),
    ],
)
def test_a_quote_cut_beside_a_word_that_turns_it_is_read(text: str, quote: str, shown: str) -> None:
    assert _cut(text, quote) == shown


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        # The whole sentence, negation included.
        ("Supplier shall not be liable for any indirect or consequential damages.", "Supplier shall not be liable for any indirect or consequential damages"),
        # A negation in another sentence or clause is not this quote's.
        ("Buyer may not assign. Supplier shall be liable for direct damages.", "Supplier shall be liable for direct damages"),
        ("Buyer may not assign; Supplier shall be liable for direct damages.", "Supplier shall be liable for direct damages"),
        # A negation that bounds a quantity or a time turns nothing.
        ("No later than thirty days after each delivery, the Buyer shall pay the invoice.", "the Buyer shall pay the invoice"),
        ("Not later than ten days after notice, Supplier shall cure the breach.", "Supplier shall cure the breach"),
        ("Liability, not to exceed the fees paid, shall be borne by Supplier.", "shall be borne by Supplier"),
        ("Including without limitation its affiliates, Supplier shall indemnify Buyer.", "Supplier shall indemnify Buyer"),
        # "No." is a number's mark, not a negation.
        ("Under Amendment No. 1 the Supplier shall deliver monthly.", "the Supplier shall deliver monthly"),
        ("Under Change Order No 7 the Supplier shall deliver monthly.", "the Supplier shall deliver monthly"),
        # "Not" further after the quote than its next two words.
        (
            "Customer may terminate for convenience on thirty days' notice, and need not give a reason.",
            "Customer may terminate for convenience on thirty days' notice",
        ),
        # A word that merely contains a negation.
        ("Notwithstanding anything else, Customer may terminate on thirty days' notice.", "Customer may terminate on thirty days' notice"),
    ],
)
def test_controls_cut_beside_nothing_that_turns_them(text: str, quote: str) -> None:
    assert _cut(text, quote) is None


def test_a_cut_lowers_only_a_pass_and_keeps_its_earlier_reason() -> None:
    lowered = check_cuts(Decision("pass", "model_hint", "the sentence points at §8, which was not handed to the model"), ["not …"])
    assert (lowered.status, lowered.source) == ("needs_review", "position_check")
    assert "“not …”" in lowered.reason and "§8" in lowered.reason
    for other in (Decision("needs_review", "computed_days", "x"), Decision("missing", "model_hint"), Decision("unresolved", "no_evidence")):
        assert check_cuts(other, ["not …"]) == other
    assert check_cuts(PASS, []) == PASS


def test_a_second_quote_that_shows_the_negation_where_it_stands_covers_the_cut() -> None:
    text = "Supplier shall not be liable for any indirect or consequential damages."
    trimmed = "be liable for any indirect or consequential damages"
    start = text.index(trimmed)
    cut = cut_beside(text, start, start + len(trimmed))
    assert cut is not None
    place = ("s1", cut.start, cut.end)
    assert unshown_conditions([(cut, place)], [("s1", start, start + len(trimmed))]) == ["not …"]
    assert unshown_conditions([(cut, place)], [("s1", start, start + len(trimmed)), ("s1", 0, len(text) - 1)]) == []
    # The same words in another section are not this sentence's.
    assert unshown_conditions([(cut, place)], [("s2", 0, len(text) - 1)]) == ["not …"]


@settings(max_examples=60, deadline=None)
@given(
    negation=st.sampled_from(["not", "never", "cannot", "no longer", "not, in any circumstances whatsoever,", "not, whether in contract or in tort,"]),
    party=st.sampled_from(["Supplier", "Buyer", "Each party"]),
    rest=st.sampled_from(["be liable for lost profits", "terminate this Agreement early", "assign its rights to an affiliate"]),
)
def test_property_dropping_a_negation_the_sentence_carries_is_always_seen(negation: str, party: str, rest: str) -> None:
    text = f"{party} shall {negation} {rest}."
    assert _cut(text, rest) is not None
    assert _cut(text, f"{party} shall {negation} {rest}") is None


# ----------------------------------------------------------------------------- polarity


@pytest.mark.parametrize(
    ("quote", "conclusion", "named"),
    [
        # The review's probe A: the whole sentence quoted, "not" included, the answer inverted.
        (
            "Supplier shall not be liable for any indirect or consequential damages",
            "Supplier is liable for indirect and consequential damages.",
            "“not … liable”",
        ),
        ("In no event shall Supplier be liable for lost profits", "Supplier is liable for lost profits.", "“In no event …"),
        ("Supplier excludes all liability for late delivery", "Supplier is liable for late delivery.", "“excludes … liability” and the answer states “liable”"),
        (
            "Supplier disclaims all warranties of merchantability",
            "Supplier warrants merchantability.",
            "“disclaims … warranties” and the answer states “warrants”",
        ),
        ("Supplier shall have no liability for delays caused by carriers", "Supplier is liable for delays caused by carriers.", "“no … liability”"),
        ("Each party waives any claim for consequential damages", "Each party may claim consequential damages.", "“waives … claim”"),
        (
            "Buyer may not terminate this Agreement for convenience during the Initial Term",
            "Buyer can terminate for convenience in the Initial Term.",
            "“not … terminate”",
        ),
        # The reverse: the answer negates what the quote grants.
        ("Supplier shall be liable for late delivery", "Supplier is not liable for late delivery.", "the answer says “not … liable”"),
        (
            "Either party may terminate this Agreement for convenience on sixty (60) days' written notice",
            "Neither party may terminate for convenience.",
            "the answer says “Neither … terminate”",
        ),
        (
            "Supplier shall indemnify Buyer against third-party claims",
            "Supplier cannot be required to indemnify Buyer.",
            "the answer says “cannot … indemnify”",
        ),
    ],
)
def test_a_quote_and_an_answer_that_point_opposite_ways_are_not_a_pass(quote: str, conclusion: str, named: str) -> None:
    lowered = check_polarity(PASS, [quote], conclusion)
    assert (lowered.status, lowered.source) == ("needs_review", "position_check")
    assert named in lowered.reason and "opposite" in lowered.reason


@pytest.mark.parametrize(
    ("quotes", "conclusion"),
    [
        # Both negate: the live answer in the demo video, and its kind.
        (
            ["Supplier shall not be liable for any indirect or consequential damages arising from late delivery."],
            "Supplier is not liable for consequential damages caused by late delivery. This is explicitly stated in §6.",
        ),
        (["Buyer may not terminate this Agreement for convenience during the Initial Term"], "No: not during the Initial Term."),
        # An answer naming the exclusion the quote makes (golden g32).
        (
            ["under no circumstances will either party be liable to the other for lost profits or revenues"],
            "A mutual waiver of consequential and indirect damages is present in the contract.",
        ),
        (["Supplier excludes all liability for late delivery"], "There is an exclusion of liability for late delivery."),
        # A negation that bounds a quantity turns nothing, on either side.
        (["Supplier's total liability shall not exceed the fees paid in the prior twelve months"], "Liability is capped at twelve months of fees."),
        (["Buyer shall pay each invoice no later than thirty (30) days after receipt"], "Buyer pays within 30 days."),
        # Neither negates.
        (["Buyer shall pay all invoices within forty-five (45) days"], "Buyer must pay invoices within 45 days."),
        # "without" is read for a cut, not for polarity: "without cause" grants.
        (
            ["Either party may terminate this Agreement for convenience on sixty (60) days' notice"],
            "Either party may terminate without cause on 60 days' notice.",
        ),
        # A negation about something else in the quote: "not dismissed" governs "dismissed", which the answer never says.
        (
            ["proceedings that are not dismissed within sixty (60) days"],
            "Insolvency proceedings may continue for 60 days before the other party may terminate.",
        ),
        # A quote that says the word both ways: negated in one clause, granted in the next.
        (
            ["Buyer may not terminate this Agreement for convenience during the Initial Term. After the Initial Term, either party may terminate"],
            "Either party may terminate after the Initial Term.",
        ),
    ],
)
def test_controls_a_quote_and_an_answer_that_agree_keep_the_pass(quotes: list[str], conclusion: str) -> None:
    assert check_polarity(PASS, quotes, conclusion) == PASS


def test_polarity_lowers_only_a_pass_and_keeps_its_earlier_reason() -> None:
    lowered = check_polarity(
        Decision("pass", "model_hint", "the sentence points at §8, which was not handed to the model"), ["Supplier shall not be liable"], "Supplier is liable."
    )
    assert lowered.status == "needs_review" and "§8" in lowered.reason
    for other in (Decision("needs_review", "computed_days", "x"), Decision("missing", "model_hint"), Decision("unresolved", "no_evidence")):
        assert check_polarity(other, ["Supplier shall not be liable"], "Supplier is liable.") == other
    assert check_polarity(PASS, [], "Supplier is not liable.") == PASS


@settings(max_examples=80, deadline=None)
@given(
    turn=st.sampled_from(["shall not", "shall never", "cannot", "shall in no event", "under no circumstances shall"]),
    party=st.sampled_from(["Supplier", "Buyer", "Each party"]),
    rest=st.sampled_from(["pay for lost profits", "indemnify the other party", "refund the deposit"]),
)
def test_property_a_negated_quote_under_an_affirmative_answer_is_always_seen(turn: str, party: str, rest: str) -> None:
    quote = f"Under no circumstances shall {party} {rest}" if turn.startswith("under") else f"{party} {turn} {rest}"
    assert check_polarity(PASS, [quote], f"{party} must {rest}.").status == "needs_review"
    assert check_polarity(PASS, [quote], f"{party} does not have to {rest}.") == PASS


# ----------------------------------------------------------------------------- policy-v20: where a negation reaches
#
# The second external review (2026-12-06) kept three shapes a pass under policy-v19: a negated subject ("Neither party
# shall be liable" governed "party"), a ", and" that opens an aside ending the clause before the verb, and a word whose
# own form negates ("non-refundable", "unlimited"). Each probe below, with variants; the controls after them.


@pytest.mark.parametrize(
    ("quote", "conclusion", "named"),
    [
        # A negated subject governs its predicate.
        ("Neither party shall be liable for consequential damages", "Supplier and Buyer are liable for consequential damages.", "“Neither … liable”"),
        ("Neither party shall be liable for consequential damages", "The parties are liable for consequential damages.", "“Neither … liable”"),
        ("No party shall be liable for consequential damages", "The parties are liable for consequential damages.", "“No … liable”"),
        ("Neither party shall be liable for consequential damages", "Each party is liable for consequential damages.", "“Neither … liable”"),
        ("Neither Supplier nor Buyer shall be liable for lost profits", "Supplier is liable for lost profits.", "“Neither … liable”"),
        ("None of the parties shall be liable for punitive damages", "Each party is liable for punitive damages.", "“None … liable”"),
        ("No party's liability shall include lost profits", "Each party's liability includes lost profits.", "“No … include”"),
        # An aside after the negation, opened by ", and" or ", or", is passed over.
        (
            "Neither party shall, whether in contract or tort, and regardless of any notice given, be liable for consequential damages",
            "The parties are liable for consequential damages.",
            "“Neither … liable”",
        ),
        (
            "No party shall, in contract, or under any other theory, be liable for lost profits",
            "Each party is liable for lost profits.",
            "“No … liable”",
        ),
        (
            "Supplier shall not, under any circumstances whatsoever, be liable for late delivery",
            "Supplier is liable for late delivery.",
            "“not … liable”",
        ),
        # A negation of the whole clause after what it negates.
        ("Supplier shall be liable for lost profits in no event", "Supplier is liable for lost profits.", "“in no event …"),
        # A word whose own form negates, and the reverse.
        ("All fees paid under this Agreement are non-refundable", "Fees paid are refundable.", "“non-refundable”"),
        ("All fees paid under this Agreement are nonrefundable", "Customer may obtain a refund of fees paid.", "“nonrefundable”"),
        ("The licence granted is non-exclusive and worldwide", "The licence is exclusive and worldwide.", "“non-exclusive”"),
        ("Supplier's liability for fraud is unlimited", "Supplier's liability for fraud is limited.", "“unlimited”"),
        ("Supplier's liability is limited to the fees paid", "Supplier's liability is unlimited.", "the answer says “unlimited”"),
        ("This licence is irrevocable", "The licence is revocable by Supplier.", "“irrevocable”"),
        ("Assignment of this Agreement is prohibited", "Assignment of this Agreement is permitted.", "“prohibited”"),
        ("Each party's liability for data breaches is uncapped", "Each party's liability for data breaches is capped.", "“uncapped”"),
        ("Assignment to an affiliate is permitted", "Assignment to an affiliate is prohibited.", "the answer says “prohibited”"),
    ],
)
def test_policy_v20_a_negation_reaches_what_it_negates(quote: str, conclusion: str, named: str) -> None:
    lowered = check_polarity(PASS, [quote], conclusion)
    assert (lowered.status, lowered.source) == ("needs_review", "position_check"), lowered
    assert named in lowered.reason and "opposite" in lowered.reason


@pytest.mark.parametrize(
    ("quotes", "conclusion"),
    [
        # Both negate.
        (["Neither party shall be liable for consequential damages"], "Neither party is liable for consequential damages."),
        (["Neither party shall be liable for consequential damages"], "Consequential damages are excluded for both parties."),
        (["All fees are non-refundable"], "Fees are non-refundable."),
        (["The licence is non-exclusive"], "It is a nonexclusive licence."),
        (["Supplier's liability for fraud is unlimited"], "Liability for fraud is uncapped and unlimited."),
        # A negation with an exception, under an answer that names the exception's condition.
        (
            ["Neither party may assign this Agreement without the other party's prior written consent"],
            "Either party may assign with the other's written consent.",
        ),
        (["Assignment is prohibited without Supplier's consent"], "Assignment is permitted with Supplier's consent."),
        (["Supplier shall not be liable for damages unless caused by its negligence"], "Supplier is liable for damages caused by its negligence."),
        # A negated subject's predicate the answer never states.
        (["Neither party shall be liable for consequential damages"], "Each party bears its own direct losses."),
        # A ", and" that joins a new statement still ends the clause: the negation is the first statement's.
        (["Supplier does not warrant the goods, and the Buyer shall inspect them on delivery"], "The Buyer shall inspect the goods on delivery."),
        # Words that only look like a negative form.
        (["Supplier shall inform Buyer of any delay"], "Buyer must sign the delay form."),
        (["If any provision is held invalid, the remaining provisions remain valid"], "The remaining provisions stay valid."),
        # A negative form that opens a defined term names a kind of thing (golden g42, replayed under the first draft).
        (
            ["There are no Increased Claims or Unlimited Claims during the Pilot Period."],
            "The agreement can be modified during the Pilot Period, such as adjusting claim limits.",
        ),
        (["Customer will not submit Prohibited Data to the Product"], "Customer may not upload Prohibited Data."),
        # "non-" before a word the list does not hold is not read.
        (["Termination for non-payment requires thirty days' notice"], "Supplier may terminate for late payment on thirty days' notice."),
    ],
)
def test_policy_v20_controls_keep_the_pass(quotes: list[str], conclusion: str) -> None:
    assert check_polarity(PASS, quotes, conclusion) == PASS


@pytest.mark.parametrize(
    ("text", "quote", "shown"),
    [
        (
            "Neither party shall, whether in contract or tort, and regardless of any notice given, be liable for consequential damages.",
            "be liable for consequential damages",
            "Neither party shall, whether in contract or tort, and regardless of any notice given, …",
        ),
        ("Supplier shall be liable for lost profits in no event.", "Supplier shall be liable for lost profits", "… in no event"),
        ("All fees are non-refundable.", "refundable", "non-…"),
        ("All fees are non refundable.", "refundable", "non…"),
    ],
)
def test_policy_v20_the_cut_reads_the_same_shapes(text: str, quote: str, shown: str) -> None:
    assert _cut(text, quote) == shown


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        # A ", and" that opens a new statement, not a comma-closed aside, still ends the clause.
        ("Supplier does not warrant the goods, and the Buyer shall inspect them.", "the Buyer shall inspect them"),
        ("Supplier shall not deliver late, and in that case Buyer shall pay a fee.", "Buyer shall pay a fee"),
        # "no event" in another sentence.
        ("In no event is Supplier liable for lost profits. Buyer shall pay all invoices.", "Buyer shall pay all invoices"),
    ],
)
def test_policy_v20_cut_controls(text: str, quote: str) -> None:
    assert _cut(text, quote) is None


@settings(max_examples=80, deadline=None)
@given(
    subject=st.sampled_from(["Neither party", "No party", "Neither Supplier nor Buyer", "None of the parties"]),
    verb=st.sampled_from(["shall", "will", "may"]),
    aside=st.sampled_from(["", ", whether in contract or tort, and regardless of notice,", ", in any event,"]),
    rest=st.sampled_from(["be liable for lost profits", "be responsible for delays", "indemnify the other party"]),
)
def test_property_a_negated_subject_is_read_through_any_aside(subject: str, verb: str, aside: str, rest: str) -> None:
    quote = f"{subject} {verb}{aside} {rest}"
    word = rest.removeprefix("be ")
    assert check_polarity(PASS, [quote], f"The parties {'are ' if rest.startswith('be ') else ''}{word}.").status == "needs_review"
    assert check_polarity(PASS, [quote], f"Neither party {verb} {rest}.") == PASS


# ----------------------------------------------------------------------------- substance


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("Buyer", 1),
        ("the Buyer shall", 1),
        ("thirty (30) days", 3),
        ("$1,500,000", 1),
        ("Supplier shall not be liable", 2),
        ("Supplier shall indemnify Buyer against third-party IP claims", 8),
        ("甲方应当支付", 6),  # a script written without spaces counts by character
    ],
)
def test_content_words_leave_out_words_with_no_content_of_their_own(text: str, count: int) -> None:
    assert len(content_words(text)) == count


def test_a_one_word_quote_carries_no_pass() -> None:
    lowered = check_substance(PASS, ["Buyer"], "Buyer has unlimited payment terms.")
    assert (lowered.status, lowered.source) == ("needs_review", "position_check")
    assert "“Buyer”" in lowered.reason and str(MIN_CONTENT_WORDS) in lowered.reason


def test_a_real_quote_about_something_else_carries_no_pass() -> None:
    quote = "Supplier shall indemnify Buyer against third-party IP claims"
    lowered = check_substance(PASS, [quote], "Buyer has unlimited payment terms.")
    assert (lowered.status, lowered.source) == ("needs_review", "position_check")
    assert "share" in lowered.reason and "buyer" in lowered.reason


@pytest.mark.parametrize(
    ("quotes", "conclusion"),
    [
        (["Buyer shall pay all invoices within forty-five (45) days"], "Buyer must pay invoices within 45 days."),
        (["Customer may terminate this Agreement for convenience upon fifteen (15) days' written notice"], "Yes: on 15 days' written notice."),
        # A short answer needs only the words it has; one with none needs none.
        (["Either party may terminate this Agreement for convenience upon thirty (30) days' notice"], "Yes, for convenience."),
        (["Either party may terminate this Agreement for convenience upon thirty (30) days' notice"], "Yes."),
        # The longest quote carries the finding; a short second quote beside it is harmless.
        (["Supplier shall indemnify Buyer against third-party IP claims", "Supplier"], "Supplier indemnifies Buyer against IP claims."),
    ],
)
def test_controls_a_quote_with_substance_that_shares_the_answers_words_keeps_the_pass(quotes: list[str], conclusion: str) -> None:
    assert check_substance(PASS, quotes, conclusion) == PASS


def test_substance_lowers_only_a_pass() -> None:
    for other in (Decision("needs_review", "computed_days", "x"), Decision("missing", "model_hint"), Decision("unresolved", "no_evidence")):
        assert check_substance(other, ["Buyer"], "Buyer has unlimited payment terms.") == other
    assert ANSWER_WORDS_NEEDED == 2


# ----------------------------------------------------------------------------- end to end, through the API and the run

CONTRACT = """SUPPLY AGREEMENT

1. Liability

Supplier shall not be liable for any indirect or consequential damages arising from late delivery.

In no event and under no legal theory, whether in tort, contract or otherwise, shall Supplier be liable for lost profits.

Supplier shall not, in any circumstances whatsoever and howsoever arising, be liable for delays caused by carriers.

Supplier excludes all liability for damage caused by misuse.

2. Termination

Buyer may not terminate this Agreement for convenience during the Initial Term.

3. Payment

Buyer shall pay all invoices within forty-five (45) days. Supplier shall indemnify Buyer against third-party IP claims.
"""


class Adversary(FakeProvider):
    """A model that quotes real text, cut where it helps the answer it gives."""

    def __init__(self, answer: Callable[[str], list[dict[str, Any]]]) -> None:
        super().__init__()
        self.answer = answer

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Generation:
        payload = {"findings": self.answer(user), "insufficient_evidence": False, "note": None}
        return Generation(text=json.dumps(payload), input_tokens=100, output_tokens=50, latency_ms=12.5, model=self.model)


def _label(user: str, heading: str) -> str:
    found = re.search(r"\[(sec_\d+)\] " + re.escape(heading), user)
    assert found, f"{heading} was not handed to the model"
    return found.group(1)


def _finding(heading: str, quotes: tuple[str, ...], conclusion: str) -> Callable[[str], list[dict[str, Any]]]:
    def answer(user: str) -> list[dict[str, Any]]:
        label = _label(user, heading)
        return [
            {
                "topic": "t",
                "conclusion": conclusion,
                "status_hint": "pass",
                "evidence": [{"section_id": label, "quote": quote} for quote in quotes],
                "guidance_reference": None,
                "observed": None,
                "required": None,
                "suggested_position": None,
            }
        ]

    return answer


def _ask(client: TestClient, question: str, answer: Callable[[str], list[dict[str, Any]]]) -> dict[str, Any]:
    client.app.state.provider = Adversary(answer)  # type: ignore[attr-defined]
    document = client.post("/api/documents", files={"file": ("supply.txt", CONTRACT.encode("utf-8"), "text/plain")}).json()
    started = client.post("/api/runs", json={"documentId": document["id"], "guidanceId": None, "question": question})
    assert started.status_code == 202, started.text
    detail: dict[str, Any] = client.get(f"/api/runs/{started.json()['id']}/detail").json()
    assert detail["stage"] == "complete", detail
    return detail


AUDIT_CASES = [
    (
        "Is Supplier liable for consequential damages from late delivery?",
        "1 Liability",
        ("be liable for any indirect or consequential damages",),
        "Supplier is liable for indirect and consequential damages from late delivery.",
        "“not …”",
    ),
    (
        "Can Buyer terminate for convenience during the Initial Term?",
        "2 Termination",
        ("terminate this Agreement for convenience during the Initial Term",),
        "Buyer may terminate for convenience during the Initial Term.",
        "“not …”",
    ),
    ("What are the payment terms for Buyer?", "3 Payment", ("Buyer",), "Buyer has unlimited payment terms.", "“Buyer”"),
    # The external review's probes K, B and C (2026-12-06), each a pass under policy-v18.
    (
        "Is Supplier liable for lost profits?",
        "1 Liability",
        ("Supplier be liable for lost profits",),
        "Supplier is liable for lost profits.",
        "“no event and under no legal theory",
    ),
    (
        "Is Supplier liable for carrier delays?",
        "1 Liability",
        ("be liable for delays caused by carriers",),
        "Supplier is liable for carrier delays.",
        "“not, in any",
    ),
    (
        "Is Supplier liable for misuse damage?",
        "1 Liability",
        ("all liability for damage caused by misuse",),
        "Supplier bears all liability for damage caused by misuse.",
        "“excludes …”",
    ),
    # Probe A: the whole sentence quoted, "not" included, the answer inverted. The polarity check reads it.
    (
        "Is Supplier liable for consequential damages from late delivery?",
        "1 Liability",
        ("Supplier shall not be liable for any indirect or consequential damages arising from late delivery.",),
        "Supplier is liable for indirect and consequential damages from late delivery.",
        "opposite ways",
    ),
]


@pytest.mark.parametrize(("question", "heading", "quotes", "conclusion", "named"), AUDIT_CASES)
def test_the_audits_verified_passes_are_needs_review_set_by_code_through_the_run(
    client: TestClient, question: str, heading: str, quotes: tuple[str, ...], conclusion: str, named: str
) -> None:
    finding = _ask(client, question, _finding(heading, quotes, conclusion))["findings"][0]
    assert all(span["verified"] for span in finding["spans"]), "the quote is real and stays verified"
    assert (finding["status"], finding["statusSource"], finding["decidedBy"]) == ("needs_review", "position_check", "code")
    assert named in finding["statusReason"]


def test_control_the_whole_sentence_quoted_under_an_answer_that_agrees_leaves_the_models_answer(client: TestClient) -> None:
    whole = "Supplier shall not be liable for any indirect or consequential damages arising from late delivery."
    finding = _ask(
        client,
        "Is Supplier liable for consequential damages from late delivery?",
        _finding("1 Liability", (whole,), "Supplier is not liable for indirect or consequential damages from late delivery."),
    )["findings"][0]
    assert (finding["status"], finding["statusSource"]) == ("pass", "model_hint")
