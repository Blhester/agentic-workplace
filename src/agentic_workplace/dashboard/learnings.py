"""Read-only learning catalog. No employee impersonation or source-file endpoint."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import yaml

EXCLUDED = {'superseded', 'invalidated', 'archived'}


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def safe_path(root, relative):
    if not isinstance(relative, str) or '\\' in relative or ':' in relative or '..' in Path(relative).parts:
        raise ValueError('Unsafe reference')
    unresolved = root / relative
    if unresolved.is_symlink() or any(p.is_symlink() for p in unresolved.parents if p != root and p.is_relative_to(root)):
        raise ValueError('Symlink reference')
    target = unresolved.resolve()
    if not target.is_relative_to(root) or Path(relative).is_absolute():
        raise ValueError('Unsafe reference')
    return target


def catalog(database):
    root = Path(database).resolve().parents[2]
    coverage, docs = [], {}

    def scan(base, recursive=False, optional=False):
        try:
            directory = safe_path(root, base)
            if not directory.is_dir():
                coverage.append({'source': base, 'state': 'absent' if optional else 'unavailable'})
                return []
            paths = sorted(directory.rglob('*.md') if recursive else directory.glob('*.md'))
            result, failed = [], 0
            for path in paths:
                if path.name == 'INDEX.md':
                    continue
                relative = path.relative_to(root).as_posix()
                try:
                    target = safe_path(root, relative)
                    if not target.is_relative_to(directory) or target.stat().st_size > 1_000_000:
                        raise ValueError('Unavailable record')
                    text = target.read_text(encoding='utf-8')
                    lines = text.splitlines()
                    if not lines or lines[0] != '---':
                        raise ValueError('Missing metadata')
                    end = lines.index('---', 1)
                    metadata = yaml.safe_load('\n'.join(lines[1:end]))
                    if not isinstance(metadata, dict):
                        raise ValueError('Invalid metadata')
                    for key in ('id','kind','author','project','task','scope','status','title','summary','guidance','limitations','reviewer','decision','proposal','proposal_sha256','session','handoff_session','reviewed_at'):
                        if metadata.get(key) is not None and not isinstance(metadata[key], str):
                            raise ValueError('Invalid metadata field')
                    if base.endswith('/knowledge-supersessions'):
                        old = metadata.get('old')
                        if (metadata.get('kind') != 'knowledge-supersession-v1' or not isinstance(old, dict)
                                or not all(isinstance(old.get(k), str) and old[k] for k in ('path','sha256'))
                                or not all(isinstance(metadata.get(k), str) and metadata[k] for k in ('replacement','replacement_sha256','proposal_sha256'))):
                            raise ValueError('Invalid supersession marker')
                    if path.name.endswith('.promotion.md'):
                        if (metadata.get('kind') != 'learning-reuse-v1'
                                or not all(isinstance(metadata.get(k), str) and metadata[k] for k in ('proposal_sha256','memory','memory_sha256'))):
                            raise ValueError('Invalid reuse marker')
                    doc = {'path': relative, 'meta': metadata, 'body': '\n'.join(lines[end+1:]).strip(), 'hash': digest(text),
                           'bytehash': hashlib.sha256(target.read_bytes()).hexdigest()}
                    docs[relative] = doc
                    result.append(doc)
                except (OSError, UnicodeError, ValueError, yaml.YAMLError):
                    failed += 1
            coverage.append({'source': base, 'state': 'partial' if failed else 'complete', 'records': len(result), 'unreadable': failed})
            return result
        except (OSError, ValueError):
            coverage.append({'source': base, 'state': 'unavailable'})
            return []

    employees, sessions, index, events = [], {}, None, None
    try:
        with closing(sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            for name, query in [('employees', 'SELECT id,home FROM employees'), ('sessions', 'SELECT id,employee,project,task FROM sessions'),
                                ('index', 'SELECT path FROM memory_fts'), ('events', 'SELECT c.id,c.session,c.created_at,c.memory_paths,s.employee,s.project,s.task FROM context_metrics c LEFT JOIN sessions s ON c.session=s.id ORDER BY c.id')]:
                try:
                    rows = [dict(r) for r in db.execute(query)]
                    if name == 'employees': employees = rows
                    elif name == 'sessions': sessions = {r['id']:r for r in rows}
                    elif name == 'index': index = {r['path'] for r in rows}
                    else: events = rows
                    coverage.append({'source': 'SQLite '+name, 'state': 'complete', 'records':len(rows)})
                except sqlite3.Error:
                    coverage.append({'source':'SQLite '+name, 'state':'unavailable'})
    except sqlite3.Error:
        coverage.append({'source':'SQLite', 'state':'unavailable'})

    assessments, proposals, publications, markers = [], [], [], []
    bases = [('company/knowledge', 'company', None)]
    markers.extend(scan('company/knowledge-supersessions', optional=True))
    # Registry homes identify allowed roots; directory discovery is never recursive organization scanning.
    for employee in employees:
        home = employee['home']
        if not isinstance(home, str) or not home.startswith('employees/') or len(Path(home).parts) != 2:
            coverage.append({'source':'employee home', 'state':'unavailable'}); continue
        for d in scan(home+'/knowledge-assessments', optional=True):
            m=d['meta']
            if m.get('kind') != 'learning-assessment-v1' or m.get('outcome') not in ('none','candidate'):
                coverage.append({'source':'assessment metadata', 'state':'partial'}); continue
            item={k:m.get(k) for k in ('author','project','task','session','outcome','proposal','proposal_sha256')}
            item.update(id=d['path'], timestamp=None, issues=[])
            joined=sessions.get(m.get('session'))
            item['session_present']=bool(joined)
            if not joined or any(joined.get(k) != m.get(v) for k,v in [('employee','author'),('project','project'),('task','task')]):
                item['issues'].append('Session join missing or inconsistent')
            if m.get('author') != employee['id']: item['issues'].append('Assessment author differs from home')
            assessments.append(item)
        for d in scan(home+'/knowledge-workflows', optional=True):
            if d['meta'].get('kind') == 'knowledge-proposal-v1':
                d['owner']=employee['id']; proposals.append(d)
        markers.extend(scan(home+'/knowledge-supersessions', optional=True))
        bases.extend((home+'/'+category,'personal',employee['id']) for category in ('knowledge','learnings','skills'))
    for base,scope,owner in bases:
        for d in scan(base, recursive=True, optional=scope=='personal'):
            m=d['meta']; status=m.get('status','active'); issues=[]; replacements=[]
            for marker in markers:
                mm=marker['meta']; old=mm.get('old') or {}
                if mm.get('kind')!='knowledge-supersession-v1' or not isinstance(old,dict) or old.get('path') != d['path']: continue
                replacement=mm.get('replacement'); valid=False
                try:
                    target=safe_path(root,replacement)
                    valid=(replacement.startswith(base+'/reviewed/') and old.get('sha256')==d['hash'] and digest(target.read_text(encoding='utf-8'))==mm.get('replacement_sha256'))
                except (OSError,ValueError,TypeError): pass
                if valid: status='superseded'; replacements.append(replacement)
                else: issues.append('Supersession evidence mismatch')
            publications.append({'id':d['path'],'path':d['path'],'title':m.get('title') or Path(d['path']).stem,
                'author':m.get('author') or owner,'project':m.get('project'),'task':m.get('task'),'scope':scope,'status':status,
                'recallable':status not in EXCLUDED,'indexed':None if index is None else d['path'] in index,
                'proposal_sha256':m.get('proposal_sha256'),'replacements':replacements,'issues':issues,
                'body':d['body'] if scope=='company' else None,'summary':m.get('summary') if scope=='company' else None,
                'limitations':m.get('limitations') if scope=='company' else None,
                'visibility':'Shared company guidance' if scope=='company' else 'Personal content and evidence redacted'})
    pending=[]
    for d in proposals:
        m=d['meta']; scope=m.get('scope'); issues=[]; review=docs.get(d['path'][:-3]+'.review.md'); r=review['meta'] if review else {}
        if m.get('author')!=d['owner']: issues.append('Proposal author differs from home')
        if m.get('id')!=Path(d['path']).stem: issues.append('Proposal identity differs from filename')
        if scope not in ('company','personal'): issues.append('Unknown requested scope')
        sources=m.get('sources',[])
        if not isinstance(sources,list): sources=[]; issues.append('Malformed source references')
        for s in sources:
            if not isinstance(s,dict) or not all(isinstance(s.get(k),str) for k in ('path','sha256','content')) or digest(s['content'])!=s.get('sha256'):
                issues.append('Source snapshot hash mismatch')
        if review and (r.get('kind')!='knowledge-review-v1' or r.get('author')!=m.get('author') or not r.get('reviewer') or r.get('reviewer')==m.get('author') or r.get('proposal_sha256')!=d['hash'] or r.get('decision') not in ('accept','reject')):
            issues.append('Review identity, independence or proposal hash mismatch')
        home=d['path'].split('/knowledge-workflows/')[0]
        matching=[a for a in assessments if a.get('proposal')==m.get('id') and a['id'].startswith(home+'/knowledge-assessments/')]
        for a in matching:
            if a.get('proposal_sha256')!=d['hash']: a['issues'].append('Assessment proposal hash mismatch'); issues.append('Assessment proposal hash mismatch')
        session=sessions.get(m.get('handoff_session'),{})
        if m.get('handoff_session'):
            if not session or session.get('employee')!=m.get('author') or session.get('project')!=m.get('project'):
                issues.append('Handoff session identity missing or inconsistent')
            if not matching:
                issues.append('Handoff candidate assessment unavailable')
            for a in matching:
                if (a['issues'] or a.get('outcome')!='candidate' or a.get('author')!=m.get('author')
                        or a.get('session')!=m.get('handoff_session') or a.get('project')!=m.get('project')
                        or a.get('task')!=session.get('task')):
                    issues.append('Handoff assessment identity inconsistent')
                    if 'Handoff assessment identity inconsistent' not in a['issues']:
                        a['issues'].append('Handoff assessment identity inconsistent')
        # A broken assessment never supplies the otherwise clean task association.
        task=session.get('task') if session else next((a.get('task') for a in matching if not a['issues']),None)
        published=[p for p in publications if p['proposal_sha256']==d['hash'] and p['author']==m.get('author')]
        direct_ids={p['id'] for p in published}
        reuse=None
        marker=docs.get(d['path'][:-3]+'.promotion.md')
        if marker:
            mm=marker['meta']; target_doc=docs.get(mm['memory']); expected_base='company/knowledge/reviewed/' if scope=='company' else home+'/knowledge/reviewed/'
            target_publication=next((p for p in publications if p['id']==mm['memory']),None)
            valid=False
            try:
                safe_path(root, mm['memory'])
                fingerprint=digest(json.dumps([m[k].strip() for k in ('title','summary','guidance','limitations','confidence')],ensure_ascii=False,separators=(',',':')))
                expected_body='# '+m['title']+'\n\n'+m['guidance']+'\n\n## Limitations\n\n'+m['limitations']
                valid=(mm['memory'].startswith(expected_base) and mm['proposal_sha256']==d['hash']
                       and target_doc is not None and target_publication is not None
                       and target_doc['bytehash']==mm['memory_sha256']
                       and target_doc['meta'].get('learning_fingerprint')==fingerprint
                       and target_doc['body'].strip()==expected_body.strip()
                       and all(target_doc['meta'].get(k)==m[k] for k in ('title','summary','limitations','confidence')))
            except (KeyError,TypeError,ValueError,AttributeError):
                pass
            if valid:
                reuse={'marker':marker['path'],'memory':mm['memory'],'memory_sha256':mm['memory_sha256']}
                if target_publication not in published: published.append(target_publication)
            else:
                issues.append('Reuse marker fingerprint, scope or memory evidence mismatch')
        decision=r.get('decision') if review else None
        if decision=='accept' and not published: issues.append('Accepted proposal has no matching publication')
        if published and decision!='accept': issues.append('Publication lacks an accepted review')
        if any(p['scope']!=scope for p in published): issues.append('Publication scope differs from proposal')
        item={'id':d['path'],'proposal':m.get('id'),'sha256':d['hash'],'title':m.get('title'),'author':m.get('author'),
              'project':m.get('project'),'task':task,'scope':scope,'status':'inconsistent' if issues else ('accepted' if decision=='accept' else 'rejected' if decision=='reject' else 'pending'),
              'reviewer':r.get('reviewer') or m.get('reviewer'),'decision':decision,'reviewed_at':r.get('reviewed_at'),
              'review_path':review['path'] if review else None,'issues':issues,'publications':[p['id'] for p in published],'reuse':reuse,
              'supersedes':(m.get('supersedes') or {}).get('path') if isinstance(m.get('supersedes'),dict) else None,
              'guidance':m.get('guidance') if scope=='company' else None,'limitations':m.get('limitations') if scope=='company' else None,
              'sources':[{'path':s.get('path') if isinstance(s.get('path'),str) and s['path'].startswith('company/knowledge/') else 'Private evidence reference redacted', 'sha256':s.get('sha256') if isinstance(s.get('sha256'),str) else None} for s in sources if isinstance(s,dict)] if scope=='company' else [],
              'visibility':'Shared company proposal; private source evidence redacted' if scope=='company' else 'Personal content and evidence redacted'}
        pending.append(item)
        for p in published:
            if p['id'] in direct_ids:
                p.update(project=m.get('project'),task=task,proposal=item['id'],lineage=item)
            else:
                p.setdefault('reused_by',[]).append(item)
            p['issues'].extend(issues)
    for a in assessments:
        if a['outcome']=='candidate' and not any(p['proposal']==a['proposal'] and p['author']==a['author'] for p in pending):
            a['issues'].append('Candidate proposal unavailable')
    for p in publications:
        if p['indexed'] is not None and p['indexed'] != p['recallable']: p['issues'].append('Index presence differs from current recall eligibility')
    projected_events=[]; malformed=0
    if events is not None:
        for e in events:
            try:
                paths=json.loads(e.pop('memory_paths'))
                if not isinstance(paths,list) or not all(isinstance(p,str) for p in paths): raise ValueError()
                # Context metadata exposes reference paths only; no private bodies or checkpoints.
                e['paths']=paths; projected_events.append(e)
            except (ValueError,TypeError): malformed+=1
        if malformed: coverage.append({'source':'context path lists','state':'partial','unreadable':malformed})
    paths=[p for e in projected_events for p in e['paths']]
    with_paths=[e for e in projected_events if e['paths']]
    metrics=None if events is None else {'builds':len(events),'valid_builds':len(projected_events),'sessions':len({e['session'] for e in events}),
        'builds_with_paths':len(with_paths),'sessions_with_paths':len({e['session'] for e in with_paths}),
        'distinct_paths':len(set(paths)),'path_appearances':len(paths),'malformed_builds':malformed,
        'window_start':min((e['created_at'] for e in events),default=None),'window_end':max((e['created_at'] for e in events),default=None)}
    return {'observed_at':datetime.now(timezone.utc).isoformat(),'state':'partial' if any(c['state'] in ('partial','unavailable') for c in coverage) else 'complete',
        'coverage':coverage,'assessments':assessments,'proposals':pending,'library':publications,'events':projected_events,'retrieval':metrics,
        'notice':'Read-only, non-atomic Markdown / SQLite observation. Personal guidance and private evidence are redacted. Filters do not authenticate identity. Application to work: not tracked.'}
