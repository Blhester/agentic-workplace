"""Trusted local operator and artist interface for avatar requests."""
import argparse
import json
from pathlib import Path
from . import AvatarError, AvatarWorkflow


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--organization',required=True)
    parser.add_argument('--assets',required=True)
    sub=parser.add_subparsers(dest='command',required=True)
    scan=sub.add_parser('scan'); scan.add_argument('--artist',required=True)
    request=sub.add_parser('request')
    for name in ('id','employee','artist','requester','notes-file'):
        request.add_argument('--'+name,required=True)
    request.add_argument('--supersedes')
    listing=sub.add_parser('list'); listing.add_argument('--artist',required=True)
    listing.add_argument('--status',choices=('pending','proposed','completed'))
    fulfill=sub.add_parser('fulfill')
    for name in ('request','artist','asset'): fulfill.add_argument('--'+name,required=True)
    approve=sub.add_parser('approve'); approve.add_argument('--request',required=True); approve.add_argument('--reviewer',required=True)
    args=parser.parse_args(); workflow=AvatarWorkflow(args.organization,args.assets)
    try:
        if args.command=='scan': result=workflow.scan(args.artist)
        elif args.command=='request': result=workflow.request(args.id,args.employee,args.artist,args.requester,Path(args.notes_file).read_text(encoding='utf-8'),supersedes=args.supersedes)
        elif args.command=='list': result=workflow.list(args.artist,args.status)
        elif args.command=='fulfill': result=workflow.fulfill(args.request,args.artist,args.asset)
        else: result=workflow.approve(args.request,args.reviewer)
    except (AvatarError,OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
