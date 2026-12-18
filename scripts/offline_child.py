"""Run a network-free test child. Fail closed when the OS cannot install isolation."""
import os
from pathlib import Path
import subprocess
import sys


def run(argv, *, isolated_dir, protected_dir=None):
    path = Path(isolated_dir).resolve()
    env = {"HOME":str(path), "TMPDIR":str(path), "PATH":os.defpath,
           "PYTHONDONTWRITEBYTECODE":"1"}
    if sys.platform == "darwin":
        # Deny network operations in the child and its descendants, including native code.
        data = Path(__file__).resolve().parents[1]/"data"
        profile = ('(version 1)(allow default)(deny network*)'
                   '(deny file-read* file-write* (subpath (param "DATA")) (subpath (param "EXTRA")))')
        args = ["/usr/bin/sandbox-exec","-D",f"DATA={data}","-D",f"EXTRA={protected_dir or data}",
                "-p",profile,*argv]
    else:
        raise RuntimeError("NATIVE_CHILD_ISOLATION_UNAVAILABLE")
    return subprocess.run(args,cwd=path,env=env,capture_output=True,text=True,timeout=15)
