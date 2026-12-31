"""Extract the bounded, text-only PDF profile used for AutoOps contract fixtures."""

from __future__ import annotations

import ctypes
import json
import math
import os
import sys
from contextlib import closing


MAX_PDF_BYTES = 2 * 1024 * 1024
MAX_MEMORY_BYTES = 512 * 1024 * 1024


class RejectedPdf(ValueError):
    pass


def _limit_windows_memory() -> None:
    from ctypes import wintypes

    class BasicLimit(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong),
            ("job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t),
            ("process_count", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority_class", wintypes.DWORD),
            ("scheduling_class", wintypes.DWORD),
        ]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimit),
            ("io_counters", ctypes.c_ulonglong * 6),
            ("process_memory_limit", ctypes.c_size_t),
            ("job_memory_limit", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t),
            ("peak_job_memory", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    limit = ExtendedLimit()
    limit.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limit.process_memory_limit = MAX_MEMORY_BYTES
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise RejectedPdf("worker_unavailable")
    if (
        not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limit), ctypes.sizeof(limit))
        or not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess())
    ):
        kernel.CloseHandle(handle)
        raise RejectedPdf("worker_unavailable")
    # Windows closes this process-owned handle when the worker exits.


def _apply_limits() -> None:
    if os.name == "nt":
        _limit_windows_memory()
        return
    import resource

    for kind, maximum in ((resource.RLIMIT_AS, MAX_MEMORY_BYTES), (resource.RLIMIT_CPU, 8)):
        current, hard = resource.getrlimit(kind)
        effective = maximum if current == resource.RLIM_INFINITY else min(current, maximum)
        resource.setrlimit(kind, (effective, hard))


def _page_lines(page, raw) -> list[dict]:
    left, bottom, right, top = page.get_bbox()
    if (
        page.get_rotation() or not all(math.isfinite(value) for value in (left, bottom, right, top))
        or (left, bottom) != (0.0, 0.0) or not 0 < right <= 2000 or not 0 < top <= 2000
        or raw.FPDFPage_GetAnnotCount(page) != 0
    ):
        raise RejectedPdf("unsupported_pdf_layout")

    lines: list[dict] = []
    with closing(page.get_textpage()) as textpage:
        for obj in page.get_objects(max_depth=1, textpage=textpage):
            if len(lines) >= 300:
                raise RejectedPdf("limit_exceeded")
            if obj.type != raw.FPDF_PAGEOBJ_TEXT or obj.level != 0:
                raise RejectedPdf("unsupported_pdf_layout")
            if raw.FPDFTextObj_GetTextRenderMode(obj) != raw.FPDF_TEXTRENDERMODE_FILL:
                raise RejectedPdf("nonvisible_text")
            channels = [ctypes.c_uint() for _ in range(4)]
            if not raw.FPDFPageObj_GetFillColor(obj, *(ctypes.byref(channel) for channel in channels)):
                raise RejectedPdf("nonvisible_text")
            red, green, blue, alpha = (channel.value for channel in channels)
            if alpha != 255 or 0.2126 * red + 0.7152 * green + 0.0722 * blue > 145:
                raise RejectedPdf("nonvisible_text")
            clip = raw.FPDFPageObj_GetClipPath(obj)
            # A valid page object's unset clip path has no backing reference.
            if not clip or raw.FPDFClipPath_CountPaths(clip) != -1:
                raise RejectedPdf("unsupported_pdf_layout")

            matrix = obj.get_matrix()
            if (
                not all(math.isfinite(value) for value in (matrix.a, matrix.b, matrix.c, matrix.d))
                or matrix.a <= 0 or matrix.d <= 0 or abs(matrix.b) > 0.0001 or abs(matrix.c) > 0.0001
            ):
                raise RejectedPdf("unsupported_pdf_layout")
            size = obj.get_font_size() * min(matrix.a, matrix.d)
            if not math.isfinite(size) or size < 8:
                raise RejectedPdf("tiny_text")
            x0, y0, x1, y1 = obj.get_bounds()
            if not (left <= x0 < x1 <= right and bottom <= y0 < y1 <= top):
                raise RejectedPdf("off_page_text")
            text = obj.extract()
            if not isinstance(text, str) or not 1 <= len(text) <= 2048:
                raise RejectedPdf("limit_exceeded")
            lines.append({"text": text, "bounds": (x0, y0, x1, y1)})

    lines.sort(key=lambda line: (-line["bounds"][3], line["bounds"][0]))
    for previous, current in zip(lines, lines[1:], strict=False):
        if current["bounds"][3] > previous["bounds"][1] + 0.5:
            raise RejectedPdf("unsupported_pdf_layout")
    return lines


def _extract(payload: bytes) -> dict:
    import pypdfium2 as pdfium
    from pypdfium2 import raw

    if not payload.startswith(b"%PDF-") or len(payload) > MAX_PDF_BYTES:
        raise RejectedPdf("invalid_pdf")
    with pdfium.PdfDocument(payload) as document:
        if not 1 <= len(document) <= 8:
            raise RejectedPdf("limit_exceeded")
        pages = []
        extracted = 0
        for index in range(len(document)):
            with closing(document[index]) as page:
                lines = _page_lines(page, raw)
            extracted += sum(len(line["text"]) for line in lines)
            if extracted > 32_000:
                raise RejectedPdf("limit_exceeded")
            pages.append(lines)
        return {"pages": pages}


def main() -> None:
    try:
        _apply_limits()
        output = _extract(sys.stdin.buffer.read(MAX_PDF_BYTES + 1))
    except RejectedPdf as error:
        output = {"error": str(error)}
    except (ImportError, MemoryError, OSError):
        output = {"error": "worker_unavailable"}
    except Exception:
        # Send a fixed classification instead of logging untrusted parser details.
        output = {"error": "invalid_pdf"}
    sys.stdout.write(json.dumps(output, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
