# C27 Required source passages in paired qualification

Paired qualification currently checks whether a finding cites the expected document IDs. A citation to an unrelated paragraph from the same document can count as required corroboration. This can inflate the accuracy measured for a model and the deterministic baseline.

For each reference citation on a matching finding, require at least one candidate citation on that finding whose source ID matches and whose verbatim quote contains the entire required reference quote. Exact and enclosing quotes satisfy the requirement. Unrelated, partial or split quotes and occurrences under another source ID do not satisfy it. Continue verifying answer grounding and cutoff through the existing rules.

Use the existing `missing_source_ids` field to identify sources with at least one unsatisfied required passage and report each such source ID once, in reference order. Preserve the existing paired report shape, outcome priority, token and latency accounting, and qualification route rules. This change applies to new paired evaluations. Archived promotion proofs keep their current matcher and historical interpretation.

Cover unrelated same-source corroboration, a valid enclosing quote, partial quotes, and multiple required passages on one source. Exercise both qualification routes through the public scoring entry point where practical.
