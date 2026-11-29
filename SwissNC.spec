# Build with: .venv/Scripts/python.exe -m PyInstaller --noconfirm SwissNC.spec
from pathlib import Path
root = Path(SPECPATH)
assets = [(str(root / name), name) for name in ('frontend', 'machines', 'templates')]
assets += [(str(root / 'examples' / name), 'examples') for name in ('simple_step_manifest.json', 'simple_step_drawing.png')]
assets += [(str(root / 'docs' / 'WINDOWS_QUICKSTART.md'), 'docs')]
if (root / 'packaging' / 'licenses').exists():
    assets.append((str(root / 'packaging' / 'licenses'), 'licenses'))
a = Analysis(['run_desktop.py'], pathex=[str(root)], binaries=[], datas=assets,
             hiddenimports=['swissnc.orchestrator', 'uvicorn.logging', 'uvicorn.loops.asyncio',
                            'uvicorn.protocols.http.h11_impl', 'uvicorn.lifespan.on'],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['anthropic', 'pytest', 'httpx', 'matplotlib', 'pandas', 'scipy', 'IPython'],
             noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='SwissNC-Evaluation',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False)
