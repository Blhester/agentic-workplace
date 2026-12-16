"""Explicit, local knowledge proposals and evidence-preserving promotion.

The operator is trusted; employee IDs and review records are not authentication.
"""
import hashlib
import json
import os
import uuid
from pathlib import Path

import yaml

from .engine import now
from .memory import Memory
from .validation import WorkplaceError, contained, identifier, nonempty, parse_yaml


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def immutable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8', newline='\n') as out:
            out.write(text); out.flush(); os.fsync(out.fileno())
        try:
            os.link(temp, path)
        except FileExistsError:
            if path.read_text(encoding='utf-8') != text:
                raise WorkplaceError(f'Existing evidence differs: {path}')
    finally:
        temp.unlink(missing_ok=True)


def document(metadata, body):
    return '---\n' + yaml.safe_dump(metadata, sort_keys=True, allow_unicode=True) + '---\n\n' + body.strip() + '\n'


def metadata(path):
    from .memory import read_document
    return read_document(path)['metadata']


class Knowledge:
    def __init__(self, engine):
        self.engine = engine

    def home(self, db, employee):
        return self.engine.employee(db, identifier(employee, 'employee'))['home']

    def proposal_path(self, home, proposal):
        return contained(self.engine.root, f'{home}/knowledge-workflows/{identifier(proposal, "proposal")}.md')

    def propose(self, author, proposal, project, sources, title, summary, guidance, limitations, supersedes=None, scope='company'):
        identifier(project, 'project')
        if scope not in ('company', 'personal'):
            raise WorkplaceError('Knowledge scope must be company or personal')
        if not isinstance(sources, list) or not 1 <= len(sources) <= 8 or len(set(sources)) != len(sources):
            raise WorkplaceError('Provide one to eight distinct accessible source paths')
        for value, label, limit in ((title,'title',160),(summary,'summary',600),(guidance,'guidance',8000),(limitations,'limitations',2000)):
            nonempty(value, label, limit)
        with self.engine.connection(write=True) as db:
            home = self.home(db, author)
            memory = Memory(self.engine)
            records = []
            for source in sources:
                content = memory.read(author, source, project, max_bytes=16000)['content']
                records.append({'path': source, 'sha256': sha(content), 'content': content})
            old = None
            if supersedes:
                personal_bases = [f'{home}/{category}/' for category in ('knowledge','learnings','skills')]
                if not supersedes.startswith('company/knowledge/') and not any(supersedes.startswith(base) for base in personal_bases):
                    raise WorkplaceError('Supersession must target company or the author\'s own personal memory')
                if supersedes.startswith('company/knowledge/') != (scope == 'company'):
                    raise WorkplaceError('Replacement scope must match the superseded memory')
                if supersedes not in sources:
                    raise WorkplaceError('The superseded record must be included among reviewed sources')
                reviewed_source = next(item for item in records if item['path'] == supersedes)
                old = {'path': supersedes, 'sha256': reviewed_source['sha256']}
            data = {'kind':'knowledge-proposal-v1', 'id':proposal, 'author':author, 'project':project, 'scope':scope,
                    'title':title, 'summary':summary, 'guidance':guidance, 'limitations':limitations,
                    'sources':records, 'supersedes':old}
            path = self.proposal_path(home, proposal)
            immutable(path, document(data, '# Knowledge proposal\n\nSource snapshots are included for independent review.'))
        return {'proposal': proposal, 'path': str(path), 'sha256': sha(path.read_text(encoding='utf-8'))}

    def _load(self, home, proposal):
        path = self.proposal_path(home, proposal)
        content = path.read_bytes()
        if len(content) > 1_000_000:
            raise WorkplaceError('Knowledge proposal exceeds 1 MB')
        text = content.decode('utf-8')
        lines = text.splitlines()
        if not lines or lines[0] != '---' or '---' not in lines[1:]:
            raise WorkplaceError('Invalid knowledge proposal frontmatter')
        end = lines.index('---', 1)
        data = parse_yaml('\n'.join(lines[1:end]))
        if data.get('kind') != 'knowledge-proposal-v1' or data.get('id') != proposal:
            raise WorkplaceError('Invalid knowledge proposal')
        return path, data, hashlib.sha256(content).hexdigest()

    def review(self, author, proposal, reviewer, decision, evidence, reviewed_sha256):
        nonempty(evidence, 'review evidence', 4000)
        if decision not in ('accept', 'reject') or reviewer == author:
            raise WorkplaceError('An independent reviewer must accept or reject')
        with self.engine.connection(write=True) as db:
            home = self.home(db, author)
            if reviewer != 'owner':
                self.home(db, reviewer)
            path, data, digest = self._load(home, proposal)
            if data.get('author') != author:
                raise WorkplaceError('Proposal author mismatch')
            if not isinstance(reviewed_sha256, str) or reviewed_sha256 != digest:
                raise WorkplaceError('Reviewed fingerprint differs from the current proposal')
            review = {'kind':'knowledge-review-v1','proposal_sha256':digest,'author':author,
                      'reviewer':reviewer,'decision':decision,'evidence':evidence,'reviewed_at':now()}
            result = path.with_name(path.stem + '.review.md')
            if result.exists():
                raise WorkplaceError('A review already exists; create a new proposal for revision')
            immutable(result, document(review, '# Independent review'))
        return {'proposal':proposal, 'review':str(result), 'decision':decision}

    def promote(self, author, proposal, scope='company'):
        if scope not in ('company', 'personal'):
            raise WorkplaceError('Knowledge scope must be company or personal')
        with self.engine.connection(write=True) as db:
            home = self.home(db, author)
            path, data, draft_hash = self._load(home, proposal)
            review_path = path.with_name(path.stem + '.review.md')
            if not review_path.is_file():
                raise WorkplaceError('Independent review is required')
            review = metadata(review_path)
            if (review.get('kind') != 'knowledge-review-v1' or review.get('decision') != 'accept'
                    or review.get('author') != author or review.get('reviewer') == author
                    or review.get('proposal_sha256') != draft_hash):
                raise WorkplaceError('Accepted independent review does not match this proposal')
            if data.get('author') != author:
                raise WorkplaceError('Proposal author mismatch')
            if data.get('scope') != scope:
                raise WorkplaceError('Promotion scope differs from the reviewed proposal')
            for source in data['sources']:
                if sha(source['content']) != source['sha256']:
                    raise WorkplaceError('Source snapshot fingerprint differs')
            supersedes = data.get('supersedes')
            if supersedes:
                is_company = supersedes['path'].startswith('company/knowledge/')
                if is_company != (scope == 'company'):
                    raise WorkplaceError('Replacement scope must match the superseded memory')
                old = Memory(self.engine).read(author, supersedes['path'], data['project'])['content']
                if sha(old) != supersedes['sha256']:
                    raise WorkplaceError('Superseded source changed; create a new proposal')
            base = 'company/knowledge' if scope == 'company' else f'{home}/knowledge'
            target = contained(self.engine.root, f'{base}/reviewed/{identifier(proposal, "proposal")}.md')
            info = {'status':'validated','title':data['title'],'summary':data['summary'],
                    'author':author,'reviewer':review['reviewer'],'review_evidence':review['evidence'],
                    'proposal_sha256':draft_hash,'limitations':data['limitations'],
                    'sources':[{'path':s['path'],'sha256':s['sha256']} for s in data['sources']]}
            if data.get('handoff_session'):
                info['confidence'] = data['confidence']
                fingerprint = sha(json.dumps([data[k].strip() for k in ('title','summary','guidance','limitations','confidence')], ensure_ascii=False, separators=(',',':')))
                info['learning_fingerprint'] = fingerprint
                if target.parent.is_dir():
                    for candidate in sorted(target.parent.glob('*.md')):
                        candidate = contained(target.parent,candidate.name)
                        from .memory import EXCLUDED, read_document
                        previous = read_document(candidate)
                        if previous['metadata'].get('learning_fingerprint') == fingerprint:
                            relative = candidate.relative_to(self.engine.root).as_posix()
                            if scope == 'company':
                                is_superseded = superseded(self.engine.root, relative, candidate.read_text(encoding='utf-8'))
                            else:
                                is_superseded = superseded(self.engine.root, relative, candidate.read_text(encoding='utf-8'),
                                    marker_base=f'{home}/knowledge-supersessions', replacement_base=f'{home}/knowledge/reviewed/')
                            if previous['status'] in EXCLUDED or is_superseded:
                                # An excluded historical record is never a usable
                                # duplicate. Preserve it and publish this newly
                                # reviewed proposal under its own identifier.
                                continue
                            expected = '# ' + data['title'] + '\n\n' + data['guidance'] + '\n\n## Limitations\n\n' + data['limitations']
                            if (previous['body'].strip() != expected.strip() or previous['metadata'].get('title') != data['title']
                                    or previous['metadata'].get('summary') != data['summary']
                                    or previous['metadata'].get('limitations') != data['limitations']
                                    or previous['metadata'].get('confidence') != data['confidence']):
                                raise WorkplaceError('Existing exact learning was modified; inspect before reuse')
                            # Scope is constrained to the reviewed company folder or this
                            # author's personal reviewed folder. Preserve the independently
                            # reviewed proposal and link it to the existing exact lesson.
                            relative = candidate.relative_to(self.engine.root).as_posix()
                            marker = path.with_name(path.stem + '.promotion.md')
                            immutable(marker, document({'kind':'learning-reuse-v1','proposal_sha256':draft_hash,
                                'memory':relative,'memory_sha256':hashlib.sha256(candidate.read_bytes()).hexdigest()}, '# Exact learning reuse'))
                            return {'proposal':proposal,'path':relative}
            text = document(info, '# ' + data['title'] + '\n\n' + data['guidance'] + '\n\n## Limitations\n\n' + data['limitations'])
            immutable(target, text)
            if supersedes:
                marker_base = 'company/knowledge-supersessions' if scope == 'company' else f'{home}/knowledge-supersessions'
                marker = contained(self.engine.root, f'{marker_base}/{proposal}.md')
                immutable(marker, document({'kind':'knowledge-supersession-v1', 'old':supersedes,
                    'replacement':target.relative_to(self.engine.root).as_posix(), 'replacement_sha256':sha(text),
                    'proposal_sha256':draft_hash}, '# Supersession record'))
        return {'proposal':proposal,'path':target.relative_to(self.engine.root).as_posix()}


def superseded(root, relative, content, *, marker_base='company/knowledge-supersessions', replacement_base='company/knowledge/reviewed/'):
    """A marker applies only while both original and replacement match evidence."""
    directory = contained(root, marker_base)
    if not directory.is_dir():
        return False
    for marker in directory.glob('*.md'):
        marker = contained(directory, marker.name)
        data = metadata(marker)
        old = data.get('old') or {}
        if data.get('kind') != 'knowledge-supersession-v1' or old.get('path') != relative or old.get('sha256') != sha(content):
            continue
        replacement = data.get('replacement', '')
        if not replacement.startswith(replacement_base) or not replacement.endswith('.md'):
            continue
        target = contained(root, replacement)
        if target.is_file() and sha(target.read_text(encoding='utf-8')) == data.get('replacement_sha256'):
            return True
    return False
