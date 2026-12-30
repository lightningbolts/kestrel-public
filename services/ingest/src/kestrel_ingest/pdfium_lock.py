"""One lock for every PDFium call in a process (K-691).

PDFium is not thread-safe: pypdfium2 documents that two threads may not call into it at once.
The statute parse pool runs four parsers, and on 2026-12-09 every Wyoming title PDF failed with
"Failed to load page" or "Data format error" while the stored files were whole. Hold this lock
around any use of a pypdfium2 document that can run off the main thread.
"""

from __future__ import annotations

import threading

PDFIUM_LOCK = threading.RLock()
