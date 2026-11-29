"""Content-versioned static URLs; unchanged assets can be reused by browsers."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from flask import current_app, url_for


@lru_cache(maxsize=256)
def _digest(path, modified_ns, size):
    return sha256(Path(path).read_bytes()).hexdigest()[:12]


def asset_url(filename):
    root = Path(current_app.static_folder).resolve()
    path = (root / filename).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Asset must be inside static directory')
    stat = path.stat()
    return url_for('static', filename=filename,
                   v=_digest(str(path), stat.st_mtime_ns, stat.st_size))
