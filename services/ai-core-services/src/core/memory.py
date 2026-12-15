"""Give memory freed by Python back to the operating system."""

import ctypes
import gc

from src.core.logger import logger

try:
    _libc = ctypes.CDLL("libc.so.6")
except OSError:  # not glibc (macOS dev machines)
    _libc = None


def release_freed_memory() -> None:
    """Collect garbage, then ask glibc to return free heap pages.

    glibc keeps freed memory for reuse instead of returning it, so after a
    resume parse or an interview the process stayed at its peak size.
    malloc_trim hands the free pages back. Cheap (milliseconds) and safe to
    call from any thread.
    """
    gc.collect()
    if _libc is None:
        return
    try:
        _libc.malloc_trim(0)
    except Exception as err:  # never let cleanup break the caller
        logger.debug("malloc_trim failed", extra={"error": str(err)})
