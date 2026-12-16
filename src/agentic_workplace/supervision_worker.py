"""Internal child entry point: register the PID before running an assignment."""
import argparse
import os
import sys

from .engine import Engine
from .supervision import register_child
from .validation import WorkplaceError


def main(argv=None):
    parser = argparse.ArgumentParser(description='Internal supervised execution worker')
    parser.add_argument('--root', required=True)
    parser.add_argument('--request', required=True)
    parser.add_argument('--lease-token', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--profile')
    parser.add_argument('--repository')
    args = parser.parse_args(argv)
    try:
        register_child(Engine(args.root), args.request, args.lease_token, args.session, os.getpid())
    except (WorkplaceError, OSError) as exc:
        print(f'worker: {exc}', file=sys.stderr)
        return 2
    from .cli import main as workplace_main
    command = ['--root', args.root, 'execute', '--session', args.session, '--lease-token', args.lease_token]
    if args.profile:
        command.extend(['--profile', args.profile])
    if args.repository:
        command.extend(['--repository', args.repository])
    return workplace_main(command)


if __name__ == '__main__':
    raise SystemExit(main())
