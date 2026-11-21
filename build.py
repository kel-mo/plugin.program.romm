#!/usr/bin/env python3
"""Build a sideloadable zip of the add-on into dist/."""
import os
import re
import subprocess
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON_ID = os.path.basename(HERE)
EXCLUDE_DIRS = {'.git', 'dist', '__pycache__', '.ruff_cache', '.claude', 'tests', '.github'}
EXCLUDE_FILES = {'build.py', '.gitignore', 'README.md'}


def version():
    with open(os.path.join(HERE, 'addon.xml'), encoding='utf-8') as f:
        return re.search(r'<addon[^>]*\sversion="([^"]+)"', f.read()).group(1)


def drop_export_ignore(paths):
    """Drop what git archive would: export-ignore on the file or any parent dir."""
    parts = {p: ['/'.join(p.split('/')[:i + 1]) for i in range(p.count('/') + 1)] for p in paths}
    names = sorted({n for ns in parts.values() for n in ns})
    out = subprocess.check_output(['git', 'check-attr', '-z', '--stdin', 'export-ignore'], cwd=HERE,
                                  input=''.join(n + '\0' for n in names).encode()).decode().split('\0')
    skip = {p for p, v in zip(out[0::3], out[2::3]) if v == 'set'}
    return [p for p in paths if skip.isdisjoint(parts[p])]


def tracked_files():
    """Ship only what git tracks; fall back to a directory walk outside a checkout."""
    try:
        out = subprocess.check_output(['git', 'ls-files', '-z'], cwd=HERE)
        return drop_export_ignore([p for p in out.decode().split('\0') if p])
    except (OSError, subprocess.CalledProcessError):
        found = []
        for base, dirs, files in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            found += [os.path.relpath(os.path.join(base, n), HERE) for n in files if not n.endswith('.pyc')]
        return found


def main():
    out_dir = os.path.join(HERE, 'dist')
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, '{}-{}.zip'.format(ADDON_ID, version()))
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for rel in tracked_files():
            if os.path.basename(rel) in EXCLUDE_FILES or EXCLUDE_DIRS.intersection(rel.split('/')[:-1]):
                continue
            z.write(os.path.join(HERE, rel), os.path.join(ADDON_ID, rel))
    print(out)


if __name__ == '__main__':
    main()
