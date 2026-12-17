"""python -m agentic_workplace.avatar_pipeline {run,on-hire,retry,backfill,jobs,show}

Explicit local commands; nothing here runs during dashboard rendering.
"""
import argparse
import json
import sys

from . import HireSpritePipeline, display_assets


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m agentic_workplace.avatar_pipeline", description=__doc__)
    parser.add_argument("--organization", required=True, help="Organization root (contains orchestration/runtime)")
    parser.add_argument("--assets", required=True, help="Workplace asset directory (contains avatars/)")
    parser.add_argument("--artist", help="Active employee who owns proposals in the avatar workflow")
    parser.add_argument("--kit", help="Compositor path (default: canonical rooms kit, else the pinned copy)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "retry", "backfill", "jobs"):
        sub.add_parser(name)
    for name in ("on-hire", "show"):
        sub.add_parser(name).add_argument("--employee", required=True)
    args = parser.parse_args(argv)
    if args.command == "show":
        result = display_assets(args.organization, args.assets, args.employee)
    else:
        if not args.artist:
            parser.error("--artist is required for this command")
        pipeline = HireSpritePipeline(args.organization, args.assets, artist=args.artist, kit=args.kit)
        result = {"run": pipeline.run, "retry": pipeline.retry, "backfill": pipeline.backfill,
                  "jobs": pipeline.jobs}.get(args.command, lambda: pipeline.on_hire(args.employee))()
    json.dump(result, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
