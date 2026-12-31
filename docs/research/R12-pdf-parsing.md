# R12 · PDF parsing and quarantine

Reviewed 2026-12-30.

The matching port exercises the .NET XML hardening described in [R4](R04-receipt-xml.md). For contracts, plain extracted text is insufficient evidence of rendering. The ingestion spike needs character bounds, font size, and color or rendering metadata. pdfplumber exposes per-character bounds and color attributes. pypdf provides extraction visitors and documents the memory cost of decompressing page content. [pdfplumber character metadata](https://github.com/jsvine/pdfplumber#char-properties) · [pypdf extraction considerations](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)

Prototype against generated documents with typed clause headings and explicit amendment dates. Test plausible visible text, off-page text, tiny type, and white-on-white text on the supported synthetic background. Quarantine uncertain visibility, malformed clause structure, and unsupported text layouts. Restrict the worker's environment and bound input size, pages, memory, elapsed time, and extracted bytes. Embedding receives only the accepted clause records.

Library selection, worker limits, and coverage of visibility conditions remain M2 work. Arbitrary PDF rendering, including occlusion and nonuniform backgrounds, requires verification beyond the first synthetic corpus.
