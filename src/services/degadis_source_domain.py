"""Source-region point checks for ordinary steady, ground-level DEGADIS cases."""
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re

from common.windows_io import io_path
from modules.module3_dispersion.degadis.parser import printed_half_quantum


@dataclass(frozen=True)
class SourceHistory:
    # Each (radius, height) pair belongs to the same CRFG output time.
    radius_height_m: tuple[tuple[float, float], ...]
    sha256: str

    def proves_absence(self, x: float, y: float, z: float) -> bool:
        """Replicate DEG4S's SRCPNT branch and zero maximum for no intersection."""
        if not all(math.isfinite(v) for v in (x, y, z)) or z < 0:
            return False
        if x >= self.radius_height_m[-1][0]:
            return False  # DEG4S sends this receptor to the downwind calculation.
        radius = math.hypot(x, y)
        return not any(r >= radius and h >= z for r, h in self.radius_height_m)


def _source_rows(scl: bytes, transfer: bytes) -> tuple[tuple[float, float], ...]:
    text = scl.decode("ascii").replace("\r", "")
    _, marker, section = text.partition("CALCULATED SOURCE PARAMETERS")
    table, end, _ = section.partition("0Source strength [kg/s]")
    if not marker or not end:
        raise ValueError("Incomplete calculated-source table")
    lines = [" ".join(line.split()) for line in table.splitlines() if line.strip()]
    heading = "Time Gas Radius Height Qstar SZ(x=L/2.) Mole frac C Density"
    headers = {
        heading + " Temperature Rich No.": ("sec m m kg/m**2/s m kg/m**3 K", 9),
        heading + " Rich No.": ("sec m m kg/m**2/s m kg/m**3", 8),
    }
    units, columns = headers[lines[1]]
    if lines[2] != units:
        raise ValueError("Unrecognized source table units")

    # STRT2SS reads four title lines, primary-source and density tables, then
    # the source history. Verify its independent row count, times and radii.
    tr = transfer.decode("ascii").replace("\r", "").split("\n")
    idx = 4
    for _ in range(2):
        count = int(tr[idx])
        if count <= 0:
            raise ValueError("Invalid TR2 table count")
        idx += 1 + count
    count = int(tr[idx])
    if count <= 0 or len(lines[3:]) != count:
        raise ValueError("Missing source history rows")
    start = idx + 1
    after = start + count
    flags = tr[after + 8].split()
    if len(flags) != 6 or flags[3] != "T" or float(tr[after + 2].split()[0]) != 0:
        raise ValueError("Source lookup requires a steady, unshifted ground source")

    history = []
    previous_time = -1.
    for i, line in enumerate(lines[3:]):
        tokens = line.split()
        values = [float(token) for token in tokens]
        if len(values) != columns or not all(math.isfinite(v) for v in values):
            raise ValueError("Invalid native source row")
        t, radius, height = values[:3]
        if t <= previous_time or (i == 0 and t != 0) or min(radius, height) < 0:
            raise ValueError("Invalid source geometry or time sequence")
        ref = tr[start + i].split()
        if len(ref) != 7:
            raise ValueError("Invalid TR2 source row")
        for token, original in zip(tokens[:2], ref[:2]):
            a, b = float(token), float(original)
            tolerance = printed_half_quantum(token) + printed_half_quantum(original)
            if not math.isfinite(b) or abs(a-b) > tolerance + max(math.ulp(a), math.ulp(b)):
                raise ValueError("Source radius or output time differs between SCL and TR2")
        previous_time = t
        history.append((radius, height))
    return tuple(history)


def load_source_history(folder: Path, execution: dict) -> SourceHistory | None:
    """Use the selected run's archived files; incomplete evidence gives no zero."""
    run_id = execution.get("run_id", "")
    if not re.fullmatch(r"dgrun_[0-9a-f]{32}", run_id):
        return None
    archived = io_path(Path(folder) / "diagnostic_output" / run_id, child_room=30)
    try:
        inp = (archived / "dgdiag1.inp").read_bytes()
        if hashlib.sha256(inp).hexdigest() != execution["input_file_hashes"]["inp"]:
            return None
        scl = (archived / "dgdiag1.scl").read_bytes()
        transfer = (archived / "dgdiag1.tr2").read_bytes()
        titles = [s.strip() for s in inp.replace(b"\r", b"").split(b"\n")[:4]]
        if len(titles) != 4 or titles[-1] != b"ORDINARY PROJECT INPUT":
            return None
        if titles != [s.strip() for s in transfer.replace(b"\r", b"").split(b"\n")[:4]]:
            return None
        _, marker, block = scl.partition(b"TITLE BLOCK")
        if not marker or titles != [s.strip() for s in block.strip().replace(b"\r", b"").split(b"\n")[:4]]:
            return None
        with (archived / "dgdiag1.lis").open("rb") as listing:
            if listing.read(len(scl)) != scl:
                return None
        rows = _source_rows(scl, transfer)
    except (OSError, KeyError, IndexError, ValueError, OverflowError):
        return None
    return SourceHistory(rows, hashlib.sha256(scl).hexdigest())
