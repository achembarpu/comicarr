#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Atomically publish a staged file without replacing an existing entry."""

import ctypes
import errno
import os
import sys
from pathlib import Path

_UNSUPPORTED_LINK = {errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM, errno.EXDEV}


def publish(staging: Path, destination: Path):
    try:
        os.link(staging, destination, follow_symlinks=False)
    except OSError as e:
        if e.errno not in _UNSUPPORTED_LINK:
            raise
        _rename_exclusive(staging, destination)


def _rename_exclusive(staging: Path, destination: Path):
    source, target = os.fsencode(staging), os.fsencode(destination)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "linux" and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(-100, source, -100, target, 1)  # AT_FDCWD, RENAME_NOREPLACE
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(source, target, 0x00000004)  # RENAME_EXCL
    elif sys.platform == "win32":
        os.rename(staging, destination)  # Windows rename fails when the target exists.
        return
    else:
        raise OSError(errno.ENOTSUP, "No atomic exclusive rename available", str(destination))
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))
