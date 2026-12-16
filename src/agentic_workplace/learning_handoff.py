"""Evidence-bound learning handoff for an employee's active assignment."""
import hashlib
import json
from .knowledge import Knowledge, document, immutable, metadata, sha
from .memory import Memory
from .validation import WorkplaceError, contained, identifier, nonempty


class LearningHandoff:
    def __init__(self, engine):
        self.engine = engine
        self.knowledge = Knowledge(engine)

    def assess(self, session_id, outcome, reviewer='', scope='', title='', summary='', guidance='', limitations='', evidence_ref='', confidence=''):
        identifier(session_id, 'session')
        if outcome not in ('none', 'candidate'):
            raise WorkplaceError('Assessment must be none or candidate')
        with self.engine.connection(write=True) as db:
            session = self.engine.session(db, session_id)
            author = session['employee']
            home = self.engine.employee(db, author)['home']
            assessment = contained(self.engine.root, f'{home}/knowledge-assessments/{session_id}.md')
            if outcome == 'none':
                if any((reviewer, scope, title, summary, guidance, limitations, evidence_ref, confidence)):
                    raise WorkplaceError('No-learning assessment must not contain candidate fields')
                record = {'kind':'learning-assessment-v1','session':session_id,'author':author,
                          'project':session['project'],'task':session['task'],'outcome':'none'}
                immutable(assessment, document(record, '# Learning assessment\n\nNo reusable learning identified.'))
                return {'session':session_id,'outcome':'none'}
            if scope not in ('personal','company'):
                raise WorkplaceError('Learning scope must be personal or company')
            if confidence not in ('low','medium','high'):
                raise WorkplaceError('Learning confidence must be low, medium or high')
            identifier(reviewer, 'reviewer')
            if reviewer == author:
                raise WorkplaceError('Learning reviewer must be independent')
            if reviewer != 'owner':
                self.engine.employee(db, reviewer)
            project = json.loads(db.execute('SELECT definition FROM projects WHERE id=?',(session['project'],)).fetchone()[0])
            if reviewer != 'owner' and reviewer not in project.get('team', []):
                raise WorkplaceError('Learning reviewer must belong to this project')
            for value,label,limit in ((title,'title',160),(summary,'summary',600),(guidance,'guidance',8000),(limitations,'limitations',2000)):
                nonempty(value,label,limit)
            if evidence_ref:
                if not isinstance(evidence_ref,str) or not evidence_ref.startswith('submission:') or not evidence_ref[11:].isdigit():
                    raise WorkplaceError('Evidence reference must be submission:<id> or empty for checkpoint')
                submission=db.execute('''SELECT b.evidence FROM submissions b JOIN sessions s ON s.id=b.session
                    WHERE b.id=? AND s.employee=? AND s.project=?''',(int(evidence_ref[11:]),author,session['project'])).fetchone()
                if not submission: raise WorkplaceError('Submission evidence is outside this employee and project')
                source_path=evidence_ref
                evidence=nonempty(submission['evidence'],'submission evidence',12000)
            else:
                source_path=f'session:{session_id}:checkpoint'
                evidence = nonempty(session['checkpoint'], 'saved checkpoint', 12000)
            proposal = identifier('handoff-'+session_id, 'proposal')
            path = self.knowledge.proposal_path(home, proposal)
            source = {'path':source_path,'sha256':sha(evidence),'content':evidence}
            data = {'kind':'knowledge-proposal-v1','id':proposal,'author':author,'project':session['project'],
                    'scope':scope,'title':title,'summary':summary,'guidance':guidance,'limitations':limitations,'confidence':confidence,
                    'sources':[source],'supersedes':None,'handoff_session':session_id,'reviewer':reviewer}
            text = document(data, '# Knowledge proposal\n\nSource checkpoint snapshot supplied for independent review.')
            if len(text.encode('utf-8')) > 12000:
                raise WorkplaceError('Learning proposal exceeds the 12000-byte handoff limit; use a shorter factual checkpoint')
            # The assessment decision is immutable: do not create a proposal after a prior no-learning decision.
            if assessment.exists():
                old=metadata(assessment)
                if old.get('outcome') != 'candidate' or old.get('proposal_sha256') != sha(text):
                    raise WorkplaceError('Session already has a different learning assessment')
            immutable(path,text)
            record = {'kind':'learning-assessment-v1','session':session_id,'author':author,
                      'project':session['project'],'task':session['task'],'outcome':'candidate',
                      'proposal':proposal,'proposal_sha256':sha(text)}
            immutable(assessment,document(record,'# Learning assessment\n\nCandidate awaiting independent review.'))
            from .communication import prepare
            from .engine import now
            prepare(db)
            message_id='learning-request-'+session_id
            definition={'id':message_id,'project':session['project'],'sender':author,'recipients':[reviewer],
                        'subject':'Learning review requested',
                        'body':f'Please independently inspect learning proposal {proposal} by {author} using learning-inspect. The author shared the checkpoint as evidence.',
                        'reply_to':None}
            digest=hashlib.sha256(json.dumps(definition,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()
            existing=db.execute('SELECT request_sha256 FROM messages WHERE id=?',(message_id,)).fetchone()
            if existing and existing[0]!=digest:
                raise WorkplaceError('Learning request conflicts with existing message')
            if not existing:
                timestamp=now()
                db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)',(message_id,session['project'],author,definition['subject'],definition['body'],None,digest,timestamp))
                db.execute('INSERT INTO message_deliveries(message,recipient) VALUES (?,?)',(message_id,reviewer))
                if reviewer != 'owner':
                    db.execute('INSERT INTO message_wakeups VALUES (?,?,?)',(message_id,reviewer,timestamp))
            return {'session':session_id,'outcome':'candidate','proposal':proposal,'sha256':sha(text),'reviewer':reviewer}

    def _inspect(self, db, project, reviewer, author, proposal):
        if reviewer == author:
            raise WorkplaceError('Learning reviewer must be independent')
        if reviewer != 'owner':
            self.engine.employee(db,reviewer)
        home=self.engine.employee(db,author)['home']
        path,data,digest=self.knowledge._load(home,identifier(proposal,'proposal'))
        if data.get('handoff_session') is None or data.get('author') != author or data.get('project') != project or data.get('reviewer') != reviewer:
            raise WorkplaceError('Learning proposal is not assigned to this reviewer and project')
        assessment=contained(self.engine.root, f"{home}/knowledge-assessments/{identifier(data['handoff_session'], 'session')}.md")
        if not assessment.is_file():
            raise WorkplaceError('Learning proposal has no completed assessment')
        assessed=metadata(assessment)
        if (assessed.get('kind') != 'learning-assessment-v1' or assessed.get('outcome') != 'candidate'
                or assessed.get('author') != author or assessed.get('proposal') != proposal
                or assessed.get('proposal_sha256') != digest):
            raise WorkplaceError('Learning proposal differs from its recorded assessment')
        session=db.execute('SELECT employee,project,checkpoint FROM sessions WHERE id=?',(data['handoff_session'],)).fetchone()
        sources=data.get('sources')
        if (not session or session['employee'] != author or session['project'] != project
                or not isinstance(sources,list) or len(sources)!=1 or not isinstance(sources[0],dict)):
            raise WorkplaceError('Learning evidence no longer matches its recorded source')
        source=sources[0]
        source_path=source.get('path','')
        if source_path == f"session:{data['handoff_session']}:checkpoint":
            recorded=session['checkpoint']
        elif source_path.startswith('submission:') and source_path[11:].isdigit():
            row=db.execute('''SELECT b.evidence FROM submissions b JOIN sessions s ON s.id=b.session
                WHERE b.id=? AND s.employee=? AND s.project=?''',(int(source_path[11:]),author,project)).fetchone()
            recorded=row['evidence'] if row else None
        else:
            recorded=None
        if recorded is None or source.get('content') != recorded or source.get('sha256') != sha(recorded):
            raise WorkplaceError('Learning evidence no longer matches its recorded source')
        definition=json.loads(db.execute('SELECT definition FROM projects WHERE id=?',(project,)).fetchone()[0])
        if reviewer != 'owner' and reviewer not in definition.get('team',[]):
            raise WorkplaceError('Learning reviewer must belong to this project')
        return path,data,digest

    def inspect(self, project, reviewer, author, proposal):
        with self.engine.connection() as db:
            path,data,digest=self._inspect(db,project,reviewer,author,proposal)
            return {'author':author,'proposal':proposal,'sha256':digest,'data':data}

    def inbox(self, project, reviewer):
        identifier(project,'project'); identifier(reviewer,'reviewer')
        result=[]
        with self.engine.connection() as db:
            if reviewer != 'owner':
                self.engine.employee(db,reviewer)
            record=db.execute('SELECT definition FROM projects WHERE id=?',(project,)).fetchone()
            if not record or (reviewer != 'owner' and reviewer not in json.loads(record[0]).get('team',[])):
                raise WorkplaceError('Learning inbox requires project membership')
            for row in db.execute("SELECT id,home FROM employees WHERE status='active'"):
                if row['id']==reviewer: continue
                directory=contained(self.engine.root,f"{row['home']}/knowledge-workflows")
                if not directory.exists(): continue
                for path in sorted(directory.glob('handoff-session-*.md')):
                    if path.name.endswith('.review.md'): continue
                    proposal=path.stem
                    try: p,data,digest=self._inspect(db,project,reviewer,row['id'],proposal)
                    except (WorkplaceError,OSError,ValueError): continue
                    review_path=p.with_name(p.stem+'.review.md')
                    item={'author':row['id'],'proposal':proposal,'title':data['title'],'sha256':digest,'state':'needs_review'}
                    if review_path.exists():
                        review=metadata(review_path)
                        message_id='learning-result-'+data['handoff_session']
                        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone()
                        if exists and db.execute('SELECT 1 FROM messages WHERE id=?',(message_id,)).fetchone():
                            continue
                        item.update(state='finish_handoff',decision=review.get('decision'),review_evidence=review.get('evidence'))
                    result.append(item)
                    if len(result)>=50: return result
        return result

    def decide(self, project, reviewer, author, proposal, decision, evidence, fingerprint):
        with self.engine.connection() as db:
            path,data,digest=self._inspect(db,project,reviewer,author,proposal)
        if digest != fingerprint:
            raise WorkplaceError('Reviewed fingerprint differs from the current proposal')
        review_path=path.with_name(path.stem+'.review.md')
        if review_path.exists():
            review=metadata(review_path)
            if review.get('reviewer') != reviewer or review.get('decision') != decision or review.get('evidence') != evidence or review.get('proposal_sha256') != digest:
                raise WorkplaceError('A different review already exists')
        else:
            self.knowledge.review(author,proposal,reviewer,decision,evidence,fingerprint)
        if decision == 'reject':
            self._result_notice(project, reviewer, author, data['handoff_session'], proposal, decision)
            return {'proposal':proposal,'decision':'reject'}
        promoted=self.knowledge.promote(author,proposal,data['scope'])
        try:
            indexed=Memory(self.engine).index()
        except Exception as exc:
            raise WorkplaceError('Memory saved but index refresh failed; retry the same decision after fixing the index') from exc
        self._result_notice(project, reviewer, author, data['handoff_session'], proposal, decision)
        return {'proposal':proposal,'decision':'accept','memory':promoted['path'],'indexed_documents':indexed['indexed_documents']}

    def _result_notice(self, project, reviewer, author, session_id, proposal, decision):
        from .communication import Mail
        return Mail(self.engine).send({'id':'learning-result-'+session_id,'project':project,
            'sender':reviewer,'recipients':[author], 'subject':'Learning review decision',
            'body':f'Learning proposal {proposal} was {decision}ed. Inspect its review evidence; acknowledge this notice after reading.',
            'reply_to':None})
