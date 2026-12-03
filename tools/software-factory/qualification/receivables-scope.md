# C23 — Mixed trade and finance receivable captions

An explicit current trade receivable comparison requires a source caption that
establishes trade scope. The generic current receivables concept also appears on
aggregate captions. The parser already withholds trade-and-other captions.
Extend the same boundary to mixed trade and finance or financing captions.

- Withhold an aggregate trade-and-finance balance from the trade-only comparison,
  single-filing observations and evidence packet. Use the existing missing-input
  outcome. An eligible trade-only prior period, inventory, and gross margin stay
  available with exact anchors.
- Preserve ordinary trade-only captions and existing trade-and-other behavior.
  A caption that explicitly excludes financing receivables can still support the
  trade scope. Coverage includes normal case, whitespace and conjunction variants.
  Scope syntax outside the tested forms still requires source qualification.
- Verify the filing comparison and the generated filing-desk packet through fixtures.
