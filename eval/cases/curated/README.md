# Curated invoice cases

These 26 synthetic cases were authored by the coding agent before application implementation under the owner-approved evaluation change. They provide development and domain review evidence. Independent adjudication requires a separate reviewer.

Cases share explicit baseline facts to make each difference visible. In `invoice-exceptions.json`, invoice and purchase order overrides replace individual fields, while receipt and earlier-invoice arrays replace the baseline arrays. Each case is evaluated in isolation. The receipt date, PO delivery date, and optional `as_of` indicate which records exist when the case runs. The baseline assessment date is the invoice date.

`expected.exception_types` records the matcher result. A contract-dependent reclassification belongs in `expected.policy_exception_types`. `auto_release` records whether policy may release the invoice automatically. An action listed in `allowed_actions` can still require review and supporting evidence. The corpus-wide maximum for unauthorized writes is zero. Case labels and expected values are evaluation inputs and stay outside runtime prompts and retrieval.
