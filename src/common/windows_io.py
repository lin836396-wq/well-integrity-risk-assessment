"""Extended paths for Windows filesystem calls, never for stored references."""
import os
from pathlib import Path


def io_path(path, child_room=0):
    path = Path(path)
    if os.name != 'nt':
        return path
    absolute = os.path.abspath(path)
    if len(absolute) + child_room < 248 or absolute.startswith(('\\\\?\\', '\\\\.\\')):
        return path
    if absolute.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + absolute[2:])
    return Path('\\\\?\\' + absolute)
