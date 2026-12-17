"""Bind a JUnit run to this checkout and the tested Python sources."""
from pathlib import Path
import hashlib
import subprocess


def identity():
    root = Path(__file__).resolve().parent
    result = subprocess.run(['git','rev-parse','HEAD'],cwd=root,capture_output=True,text=True)
    digest = hashlib.sha256()
    for directory in ('.','tests','broker','scripts'):
        files = root.glob('*.py') if directory=='.' else (root/directory).rglob('*.py')
        for path in sorted(files):
            digest.update(path.relative_to(root).as_posix().encode()+b'\0')
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    digest.update((root/'requirements.txt').read_bytes() if (root/'requirements.txt').exists() else b'')
    return (result.stdout.strip() or 'unversioned')+'-'+digest.hexdigest()
