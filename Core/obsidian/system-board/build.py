"""Build one installable System board from reviewed runtime files only."""
import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


RUNTIME = (
    'manifest.json', 'main.js', 'worker.js', 'canvas.js', 'opinion.js',
    'cat.js', 'open.js', 'style.css', 'card.css', 'reader.py', 'feedback.py',
    'board_signals.py', 'layout.py', 'methods.mjs',
)


def build(output: Path) -> Path:
    """Package the plugin next to, but independent of, the System release."""
    folder = Path(__file__).resolve().parent
    files = {name: (folder / name).read_bytes() for name in RUNTIME}
    manifest = json.loads(files['manifest.json'])
    if manifest['id'] != 'system-board':
        raise ValueError('插件目录必须为 system-board')
    output.mkdir(parents=True, exist_ok=True)
    bundle = output / f"system-board-{manifest['version']}.zip"
    with ZipFile(bundle, 'w') as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo('system-board/' + name), data, compress_type=ZIP_DEFLATED)
    return bundle


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='输出目录')
    print(build(parser.parse_args().output))
