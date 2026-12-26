from pathlib import Path

root = Path(SPECPATH)
analysis = Analysis(
    [str(root / "standings_runtime.py")],
    pathex=[str(root.parents[1] / "api")],
    excludes=["numpy", "pandas", "pyarrow"],
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive, analysis.scripts, [], exclude_binaries=True,
    name="nfldb-standings", console=True, upx=False,
)
COLLECT(executable, analysis.binaries, analysis.datas, name="nfldb-standings", upx=False)

