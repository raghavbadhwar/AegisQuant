# C15 — EDGAR acceptance and filed dates

Allow a verified SEC filing accepted after the same-day filing cutoff and assigned the next
business day's filed date to reach the existing filing comparison and research packet.
EDGAR acceptance is a timestamp. The assigned filing date is a calendar field. The
comparison and normalized fact model must accept either ordering between those two fields.
Both remain required for a verified filing. Preserve both source clocks verbatim.

Availability remains no earlier than either date. Retain the existing conservative
availability calculation, accession and source hash verification, and point-in-time source
gating. Never expose a fact or source before its availability. Missing acceptance remains
unsupported. Preserve normal behavior for previously captured same-day filings.

Acceptance covers a synthetic next-filed-day receipt with distinct UTC times, the initial
unsupported result just before availability, and the eligible comparison and desk packet
at availability. An archived official filing can qualify the real path separately.
