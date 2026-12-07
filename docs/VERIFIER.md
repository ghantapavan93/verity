# The verifier's rules, and why each exists

`backend/app/verify/spans.py` decides whether a quote exists in a section's text. Its module docstring states the
ladder of tiers and the rules in force; this page keeps the history of each rule: the version that added it and the
failure it closed. Moved here from the docstring on 2026-12-06; the code did not change.

A quote that begins with the section's own label ("13.1 Defining Variables Variables have …") or
its heading alone is retried without it, and the tier is reported as ``unprefixed:<tier>``. The
number is recognised only as written and followed by its heading, never on its own (verifier v4):
before, "15 days' notice" under §1.5 lost its digits and verified against "45 days' notice".

There is no similarity-ratio tier. A census of every withheld quote (2026-09-28)
found a 0.994 ratio hiding a changed digit, and in a contract the digit is the point. The alnum
tier forgives what a person would not notice and nothing a person would.

At every tier a match may not split a run of letters and digits at either edge (verifier v3, after the
review of 2026-09-29): "5 days" is not inside "fifteen (15) days" and "$1,500" is not
inside "$11,500". A verbatim quote that drops a neighbouring word ("less than 30 days" for "not less
than 30 days") is still found, and the highlight shows the word it dropped. Found is not support: since policy-v18 a
pass resting on such a quote goes to review, with the word named (runs.status.cut_beside).

Nor may it begin or end inside a number (verifier v8, after the review of 2026-10-13, F-03): until
then a comma or a point between digits was an edge, so "$1,500" was found exact in "$1,500,000", "$15" in
"$15.50" and "Section 5" in "Section 5.2", and a sign, a currency or percent sign and the parentheses of an
accounting negative could be cut off. What belongs to a number is read once, in verify/tokens.py.

Nor may a sign be lost from an amount written with a magnitude letter (verifier v9, the legal evaluation's blocker B1,
2026-10-14): "$5M" was read as a word, so "Adjustment Amount $5M" verified against "Adjustment Amount -$5M" and "$5M"
was found word for word inside "-$5M". From v9 such an amount is a number like any other, and inside a number written
with a sign or parentheses every edge splits it, a space included: "10K" is not found inside "-USD 10K".

Nor may it split a word at a combining mark or a joiner, or say anything without a letter or a digit (verifier v11, the
break audit, 2026-10-30). A mark written after its letter (a decomposed "é" is "e" and U+0301) and a zero-width joiner or
non-joiner inside a word (Persian writes "non-" as "غیر" and U+200C before the word it negates) belong to that word, as
Unicode's word boundaries read them: "paye" was found inside a decomposed "payé", and "قابل" ("refundable") inside
"non-refundable", written so. A quote of punctuation alone, "." from an empty answer, was found exact in any text with a
full stop.
From v11 a number also keeps a comparator, a plus sign or a leading decimal point, and "/" or ":" joins its digits
(verify/tokens.py), and inside a number opened by any of them every edge splits it: "5%" is not inside ".5%".
