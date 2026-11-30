"""Rebuild WellStationRisk's precise-distance DEG2S from the archived official sources.

Use the WinLibs x86_64 POSIX/SEH UCRT GCC 16.2.0 r3 distribution, archive
winlibs-x86_64-posix-seh-gcc-16.2.0-mingw-w64ucrt-14.0.0-r3.7z, from
https://github.com/brechtsanders/winlibs_mingw/releases/tag/16.2.0posix-23.1.3-14.0.0-ucrt-r3
SHA-256 db014a73b71907c6c778fd1c938056cddcae9023f89f8dfff7783d9e45baf975.

From the project root, with the toolchain extracted into build/toolchain:

  python 02_软件源代码/native/degadis/build_solver.py
    01_项目技术文档/09_DEGADIS官方参考资料_12260/extracted/Degsrc
    build/toolchain/mingw64/bin/gfortran.exe
    build/degadis-rebuild build/DEG2S_precise.exe

Pass the four arguments on the same command line. Work must be a new directory.
The upstream solver archive is read-only. The static executable requires only
Windows system DLLs and generates its station distances in the same WRITE as
their concentrations. Both official SSOUT branches retain the original fields.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess


UNITS = """DEG2S AFGEN DATTIM ESTRT2SS GAMMA INCGAMMA LIMIT PSS PSSOUTSS
RIPHIF RKGST RUNNAME SERIES SSG SSGOUTSS SSOUT STRT2SS SURFAC TPROP TRAP ZBRENT""".split()
PARAMETERS = ["DEG1.PRM", "DEG2.PRM", "DEGIN.PRM"]
SOURCE_DIGEST = "2c84f36c6282b30471a937ce5c9fe0f94d314d0968cb99d6f1117a489c3acb9e"
BINARY_DIGEST = "069575a35086c89798fc1bd030cb4827410705ff8086b8aa2a0b7b541264e595"


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"Unexpected upstream source at {old!r}")
    return text.replace(old, new)


def build(source: Path, compiler: Path, work: Path, output: Path) -> None:
    entries = sorted([f"{name}.FOR" for name in UNITS] + PARAMETERS)
    digest = hashlib.sha256()
    for filename in entries:
        digest.update(filename.encode("ascii") + b" " + hashlib.sha256((source / filename).read_bytes()).digest())
    if digest.hexdigest() != SOURCE_DIGEST:
        raise ValueError("Official DEG2S sources differ from the tested release archive.")
    if work.is_relative_to(source.parent) or output.is_relative_to(source.parent) or output.exists():
        raise ValueError("Pick new output and work paths outside the archived solver.")
    work.mkdir(parents=True, exist_ok=False)
    for filename in PARAMETERS:
        shutil.copyfile(source / filename, work / filename)
    for name in UNITS:
        text = (source / f"{name}.FOR").read_text(encoding="latin1")
        if name == "DEG2S":
            # Keep the original three header lines aligned with the wider first field.
            for old, new in (("1X,'Distance',2x", "8X,'Distance',10x"),
                             ("/,1x,11x,1x,'Fraction'", "/,1x,26x,1x,'Fraction'"),
                             ("4X,'(m)',4x,11x", "11X,'(m)',12x,11x")):
                if text.count(old) != 2:
                    raise ValueError("Unexpected upstream profile table header")
                text = text.replace(old, new)
        # Use the upstream GAMMA.FOR implementation, including with modern compilers.
        if name == "RIPHIF":
            text = replace_once(text, "data phic/3.1D0/", "external gamma\n\tdata phic/3.1D0/")
        if name == "INCGAMMA":
            text = replace_once(text, "dimension cof(6)", "external gamma\n\tdimension cof(6)")
        if name == "SSOUT":
            text = replace_once(text, "11(1X,1PG9.3,1X)", "1X,ES24.16E3,1X,10(1X,1PG9.3,1X)")
            text = replace_once(text, "3(1X,1PG9.3,1X),2x,0PF7.4", "1X,ES24.16E3,1X,2(1X,1PG9.3,1X),\n     .        2x,0PF7.4")
        if name == "RUNNAME":
            text = replace_once(text, "call getarg(nnn, buffer1, status)", "call get_command_argument(1, buffer1, length=narg)\n\tstatus = narg")
        if name == "DATTIM":
            text += """
      subroutine gettim(ih,im,is,ic)
      integer ih, im, is, ic, v(8)
      call date_and_time(values=v)
      ih=v(5)
      im=v(6)
      is=v(7)
      ic=v(8)/10
      end
      subroutine getdat(iy,im,id)
      integer iy, im, id, v(8)
      call date_and_time(values=v)
      iy=v(1)
      im=v(2)
      id=v(3)
      end
"""
        (work / f"{name}.for").write_text(text, encoding="latin1")
    env = os.environ.copy()
    env["PATH"] = str(compiler.parent) + os.pathsep + env["PATH"]
    args = ["-std=legacy", "-fdec", "-fno-automatic", "-ffp-contract=off",
            "-ffixed-line-length-none", "-fallow-argument-mismatch", "-O0",
            "-static", "-Wl,--no-insert-timestamp", "-s"]
    # The Windows linker expects its library arguments in the ANSI codepage.
    # Relative paths keep a Chinese project root out of those arguments.
    libdirs = [compiler.parents[1] / "lib/gcc/x86_64-w64-mingw32/16.2.0",
               compiler.parents[1] / "x86_64-w64-mingw32/lib", compiler.parents[1] / "lib"]
    for libdir in libdirs:
        relative = os.path.relpath(libdir, work) if work.drive == libdir.drive else str(libdir)
        library = relative.replace("\\", "/")
        args.extend(["-B" + library + "/", "-L" + library])
    cmd = [str(compiler), *args, *[name + ".for" for name in UNITS], "-o", "solver.exe"]
    subprocess.run(cmd, cwd=work, env=env, check=True)
    rebuilt = work / "solver.exe"
    if hashlib.sha256(rebuilt.read_bytes()).hexdigest() != BINARY_DIGEST:
        raise ValueError("Rebuilt DEG2S differs from the tested binary. Check the toolchain and sources.")
    with output.open("xb") as target, rebuilt.open("rb") as binary:
        shutil.copyfileobj(binary, target)
    print(output, BINARY_DIGEST)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "compiler", "work", "output"):
        parser.add_argument(key, type=Path)
    params = parser.parse_args()
    build(**{k: v.resolve() for k, v in vars(params).items()})
