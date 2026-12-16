"""Create one request-specific original SVG without changing the manifest.

The caller verifies the request and employee through the organization workflow.
This utility does not read or modify the employee registry or request database.
"""
import argparse
import hashlib
import html
import re
from pathlib import Path

from generate import PEOPLE, make

REQUEST_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$')
COLOR = re.compile(r'^#[0-9A-Fa-f]{6}$')


def color(value):
    if not COLOR.fullmatch(value):
        raise argparse.ArgumentTypeError('Use a six-digit hex color, e.g. #456789')
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request-id', required=True, help='Verified request ID; letters, numbers, underscore and hyphen only')
    parser.add_argument('--name', required=True, help='Registered employee display name for accessible label')
    parser.add_argument('--hair', type=color)
    parser.add_argument('--skin', type=color)
    parser.add_argument('--coat', type=color)
    parser.add_argument('--accent', type=color)
    parser.add_argument('--art-root', type=Path, default=Path(__file__).resolve().parent,
                        help='Artwork root (default: this directory); use a temporary root for tests')
    args = parser.parse_args()
    if not REQUEST_ID.fullmatch(args.request_id):
        parser.error('request ID must be 1–80 letters, numbers, underscores or hyphens, beginning with a letter or number')
    if not args.name.strip() or len(args.name) > 120 or any(ord(c) < 32 for c in args.name):
        parser.error('name must be nonempty, at most 120 characters, with no control characters')
    _, *defaults = PEOPLE['generic']
    colors = [given or default for given, default in zip((args.hair, args.skin, args.coat, args.accent), defaults)]
    svg = make(html.escape(args.name, quote=True), *colors, 'idle').encode('utf-8')
    directory = args.art_root / 'avatars'
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f'{args.request_id}-idle.svg'
    try:
        with target.open('xb') as output:
            output.write(svg)
    except FileExistsError:
        parser.error(f'{target} already exists; preserve prior work and use a new request ID')
    print(f'path: avatars/{target.name}')
    print(f'sha256: {hashlib.sha256(svg).hexdigest()}')
    print('Unspecified colors use generic art defaults; they are not employee preferences.')

if __name__ == '__main__':
    main()
