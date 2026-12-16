"""Trusted local operator interface for reviewed knowledge development."""
import argparse
import json
from pathlib import Path

from .engine import Engine
from .knowledge import Knowledge
from .validation import WorkplaceError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--organization', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    proposal = commands.add_parser('propose')
    proposal.add_argument('--file', type=Path, required=True, help='UTF-8 JSON proposal')
    review = commands.add_parser('review')
    for name in ('author','proposal','reviewer','decision','evidence-file','proposal-sha256'):
        review.add_argument('--'+name, required=True)
    promote = commands.add_parser('promote')
    promote.add_argument('--author', required=True)
    promote.add_argument('--proposal', required=True)
    promote.add_argument('--scope', choices=('company','personal'), default='company')
    args = parser.parse_args()
    knowledge = Knowledge(Engine(args.organization))
    try:
        if args.command == 'propose':
            result = knowledge.propose(**json.loads(args.file.read_text(encoding='utf-8')))
        elif args.command == 'review':
            result = knowledge.review(args.author,args.proposal,args.reviewer,args.decision,
                                      Path(args.evidence_file).read_text(encoding='utf-8'),args.proposal_sha256)
        else:
            result = knowledge.promote(args.author,args.proposal,args.scope)
    except (OSError, ValueError, TypeError, KeyError, WorkplaceError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
