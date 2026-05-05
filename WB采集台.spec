# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules


# PyInstaller 执行 spec 时不提供 __file__，以当前工作目录为项目根目录。
ROOT = Path.cwd().resolve()
WB_DIR = ROOT / "wb"

# 1) 包模式模块（wb.*）
hiddenimports = set(collect_submodules("wb"))

# 2) 兼容代码里的“顶层导入”写法（import wb_db / import services...）
for p in WB_DIR.glob("*.py"):
    if p.name.startswith("_") or p.name == "__init__.py":
        continue
    stem = p.stem
    hiddenimports.add(stem)         # 顶层: wb_db
    hiddenimports.add(f"wb.{stem}") # 包名: wb.wb_db

for p in (WB_DIR / "services").rglob("*.py"):
    if p.name.startswith("_") or p.name == "__init__.py":
        continue
    rel = p.relative_to(WB_DIR / "services").with_suffix("")
    mod = ".".join(rel.parts)
    hiddenimports.add(f"services.{mod}")
    hiddenimports.add(f"wb.services.{mod}")

for p in (WB_DIR / "ui").rglob("*.py"):
    if p.name.startswith("_") or p.name == "__init__.py":
        continue
    rel = p.relative_to(WB_DIR / "ui").with_suffix("")
    mod = ".".join(rel.parts)
    hiddenimports.add(f"ui.{mod}")
    hiddenimports.add(f"wb.ui.{mod}")

# 3) 打包环境下曾出现漏收的标准库
hiddenimports.update({"cgi", "http", "http.server"})
# 4) 运行时动态导入（数据库连接）
hiddenimports.update({"pymysql", "pymysql.cursors", "pymysql.converters", "pymysql.connections"})

a = Analysis(
    ['wb\\wb_browser_ui.py'],
    pathex=['wb'],
    binaries=[],
    datas=[('wb\\wbweb', 'wb\\wbweb'), ('wb\\wb_config.json', 'wb')],
    hiddenimports=sorted(hiddenimports),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='WB采集台',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='WB采集台',
)
