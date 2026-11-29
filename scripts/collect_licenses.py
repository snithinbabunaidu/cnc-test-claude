"""Collect notices for the libraries included in the evaluation executable."""
import importlib.metadata as metadata
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dest = root / 'packaging' / 'licenses'
dest.mkdir(parents=True, exist_ok=True)
packages = ['fastapi', 'starlette', 'pydantic', 'pydantic-core', 'annotated-types', 'annotated-doc',
            'typing-extensions', 'typing-inspection', 'uvicorn', 'anyio', 'idna', 'sniffio', 'click',
            'h11', 'python-multipart', 'pyyaml', 'shapely', 'numpy', 'pillow', 'pypdfium2', 'colorama',
            'setuptools', 'packaging']
versions = []
for name in packages:
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        continue
    versions.append(f'{name}=={dist.version}')
    parts = [f'{name} {dist.version}\n', dist.read_text('METADATA') or '']
    for file in dist.files or []:
        if any(term in file.name.lower() for term in ('license', 'notice', 'copying')):
            path = dist.locate_file(file)
            if path.is_file() and path.stat().st_size < 2_000_000:
                parts.append(f'\n--- {file} ---\n' + path.read_text(encoding='utf-8', errors='replace'))
    (dest / f'{name}.txt').write_text('\n'.join(parts), encoding='utf-8')
base = Path(sys.base_prefix)
python_license = base / 'LICENSE.txt'
if python_license.exists():
    (dest / 'Python.txt').write_text(python_license.read_text(encoding='utf-8'), encoding='utf-8')
for index, path in enumerate((base / 'tcl').rglob('license.terms')):
    (dest / f'TclTk-{index}.txt').write_text(path.read_text(encoding='utf-8'), encoding='utf-8')
(dest / 'VERSIONS.txt').write_text('\n'.join(versions), encoding='utf-8')
print(f'Collected {len(versions)} dependency notices in {dest}')
