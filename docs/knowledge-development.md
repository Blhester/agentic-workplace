# Knowledge development

The trusted local operator can assemble a proposal from one to eight existing,
scoped Markdown sources. The proposal stores exact source snapshots and hashes,
the author's proposed guidance, a bounded summary, and explicit limitations. It
does not generate a learning or decide whether the guidance follows from the
evidence. The author must intentionally share the proposal and its source
snapshots with the reviewer. Do not include material the reviewer may not see.
Sources can be company knowledge, the author's own knowledge/learnings/skills,
or decisions in a project to which the author belongs; another employee's
private memory is not a permitted source.

Create a UTF-8 JSON file with this shape, substituting real evidence:

```json
{
  "author": "emp-0001",
  "proposal": "example-review",
  "project": "example",
  "sources": ["projects/example/decisions/observed.md"],
  "title": "Review an observed boundary",
  "summary": "A concise evidence-based summary.",
  "guidance": "Proposed guidance with its context.",
  "limitations": "Where this observation may not apply.",
  "scope": "company",
  "supersedes": null
}
```

Run `python -m agentic_workplace.knowledge_cli --organization PATH propose --file proposal.json`.
The proposal is a Markdown document under the author's `knowledge-workflows`
directory, outside automatic recall. An independent active employee or owner
reviews the exact document and source snapshots. The reviewer records an actual
decision and evidence with `python -m agentic_workplace.knowledge_cli
--organization PATH review --author AUTHOR --proposal ID --reviewer REVIEWER
--decision accept --evidence-file REVIEW.txt --proposal-sha256 DIGEST`. Supply
the SHA-256 of the exact file the reviewer inspected, rather than computing it
after inspection; the proposal command reports the initial digest. A changed
file causes review to fail. An author cannot review their own
proposal. Rejections remain as evidence; use a new proposal ID for revision.

After acceptance, run `python -m agentic_workplace.knowledge_cli --organization
PATH promote --author AUTHOR --proposal ID`. Promotion checks that the proposal
still matches the review, publishes a reviewed company Markdown document, and
preserves the draft, source snapshots and review. It is idempotent for identical
content. Run `workplace memory-index` to rebuild the disposable search index;
verify the available command name with `workplace --help`. Reviewed knowledge is
revisable guidance and never becomes a mandatory standard automatically.

To supersede existing shared knowledge, include its `company/knowledge/...md`
path both in `sources` and as `supersedes`. Acceptance must cover that original
and its proposed replacement. Promotion preserves the original bytes and writes
an independent Markdown supersession record. Automatic indexing and recall omit
the old record only while its original and replacement still match their recorded
fingerprints; direct scoped reads can still inspect it. If promotion stops after
publishing the new document but before its supersession record, repeat promotion.
For the author's own personal knowledge, learning or skill record, include that
path among the sources and as `supersedes`, set proposal `scope` to `personal`,
and use `promote --scope personal`. The reviewed scope cannot be changed at
promotion. Replacement and marker remain in the author's personal scope; the
original remains directly readable. Another employee's private record cannot be
a source or supersession target. The same independent review is required for
personal replacement; the author must intentionally disclose proposal snapshots
to the reviewer.

The filesystem stores these Markdown records as the authority. File creation is
exclusive and atomically published with hard links; this requires filesystem
support and does not guarantee power-loss durability. A locally trusted operator
can impersonate a reviewer or change files: these records are not cryptographic
signatures, access-control enforcement, or proof that a person actually reviewed
the content. SHA-256 binds a review to the exact proposal and records evidence
fingerprints; it cannot establish semantic correctness. Proposal snapshots may
contain private information and are not an OS privacy boundary.

## Repeatable evaluation

`python -m unittest test_knowledge -v` exercises source snapshots, independent
review, tamper/rejection, scope isolation, supersession and stale-index checks.
The fixed recall fixture contains six positive/negative cases across company, own-personal, other-personal, and project scope, including a fictional intake handoff example. Six passing cases demonstrate only these lexical examples; they do not measure production recall, semantic quality, knowledge reuse, or model behavior. No production employee memory is read or modified by this fixture.
