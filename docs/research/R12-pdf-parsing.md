# R12 · PDF parsing and quarantine

Reviewed 2026-12-30.

The matching port exercises the .NET XML hardening described in [R4](R04-receipt-xml.md). For contracts, plain extracted text is insufficient evidence of rendering. The ingestion spike needs character bounds, font size, and color or rendering metadata. pdfplumber exposes per-character bounds and color attributes. pypdf provides extraction visitors and documents the memory cost of decompressing page content. [pdfplumber character metadata](https://github.com/jsvine/pdfplumber#char-properties) · [pypdf extraction considerations](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)

Prototype against generated documents with typed clause headings and explicit amendment dates. Test plausible visible text, off-page text, tiny type, and white-on-white text on the supported synthetic background. Quarantine uncertain visibility, malformed clause structure, and unsupported text layouts. Restrict the worker's environment and bound input size, pages, memory, elapsed time, and extracted bytes. Embedding receives only the accepted clause records.

## M2 implementation

The generator writes a text-only PDF using pypdf 7.4.0, which is BSD-3-Clause licensed. Generation and extraction use different libraries. The first generator dependency set would have pulled a Pillow version with an open advisory, so it was discarded before installation. [pypdf release](https://pypi.org/project/pypdf/7.4.0/) · [Pillow advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)

Extraction uses pypdfium2 5.15.2 and the bundled PDFium `159.0.8149.0` build. The pypdfium2 distribution includes BSD-3-Clause, Apache-2.0, and dependency license notices. The worker checks text objects against opacity, clipping, bounds, minimum font size, and stable section layout. It caps the PDF at 2 MiB and eight pages, sets a 512 MiB process memory limit, and receives only the document bytes and a small environment. The parent applies a ten-second timeout and checks approved source digests and amendment metadata. [pypdfium2 release](https://pypi.org/project/pypdfium2/5.15.2/) · [PDFium clipping implementation](https://pdfium.googlesource.com/pdfium/+/refs/heads/main/fpdfsdk/fpdf_transformpage.cpp)

Tests cover a poisoned amendment, white and invisible content, tiny and off-page content, Unicode controls, malformed input, and manifest mismatches. A quarantined amendment keeps the approved supersession link and contributes no text to the vector index. This supported layout is for reviewed synthetic fixtures. Arbitrary PDF uploads require additional isolation and rendering validation before use. [Ingestion tests](../../tests/test_contract_ingest.py)
