# Portable source release review

This review separates reusable source from private runtime data. The candidate
history starts at public baseline `533f9b8f9ca7f83e7d45089f04ca76b061d6457f`;
no existing organization-specific commits were merged or made ancestors.

## Reviewed source snapshots

- `1bbd779422f12bf78a950c8d454f524d36b7b0e3`: reusable runtime,
  dashboard, skill, generic artwork, definitions, documentation and tests.
- `1b194bc8f768a29f031bd1a2900613e0b23ce65a`: isolates the new Git ignore
  tests from host Git configuration and reports initialization errors.
- `e78132255245a914d6ae9e01edef7453c838e18f` and
  `81a35614d4e806c9ed036bcf64f7d3935864f70b`: private artwork migration and
  reusable starter documentation refinements.
- `494d9795a3819cc338b7f5d893fd710211016793`: concept-only descendant of the
  first source snapshot, preserving generic artwork and the twelve-seat
  prototype. Its changes can be reapplied to the final reusable source without
  inheriting the original private branch history.
- `d27bc3038e3edebed999d1916924f5961061a9a7`: the same sanitized concept
  change rebased onto the complete reusable candidate.

The final candidate commit IDs are supplied alongside this report by the
operator. A report cannot contain the identifier of its own Git commit.

## Included and excluded

The reusable snapshot includes dashboard overview, task history, inbox and
learning catalog; avatar request and approval workflows with generic artwork;
communication, supervision, independent review dispatch and learning handoff;
the installable organization skill and launcher; and the founding employee,
policies, schemas, examples and tests. Tests use clearly fictional identities
and data. The original private report used by one test was replaced with a
synthetic learning fixture.

The concept snapshot adds anonymous four- and twelve-desk designs and a
standalone prototype using numbered fictional people. Its image-generation
prompts and provenance are retained. It is a design proposal, not an
implemented dashboard layout, avatar system, or display of live activity.

Existing employee records other than the founder, named avatar assets,
personal preferences, project artifacts, messages, private reports and
screenshots, live databases, environment secrets, local configuration and
machine-specific paths were excluded. Existing local source and runtime data
were left in place. Existing private avatar mappings and artwork can be retained
outside the repository and selected with the `--assets` option, as described in
the dashboard upgrade instructions. No attempt was made to rewrite previously
published Git history; this review covers newly proposed commits and their
staged contents. An existing public baseline commit includes a personal
author/committer email in Git metadata. The proposed new commits use non-personal
author and committer metadata; they do not remove the older published metadata.

`.gitignore` protects new employee directories, personal and company memory
records, projects, inboxes, runtime databases and sidecars, custom avatars,
local skill bindings, local overrides and common secret formats. Generic
sprites, the founder's bootstrap files and employee templates remain trackable.
Complete `runtime.local.yaml` and `execution.local.yaml` overrides provide a
supported ignored location for local settings. Git ignore rules do not protect
already tracked files or forced additions: changes to tracked founder/company
defaults or the avatar manifest still require careful review before publishing.

## Verification and limits

A fresh initialization in a temporary copy of the bootstrap produced exactly
one active founder and no projects, tasks or sessions. Twenty dashboard tests
passed with a separately configured headless Chromium, including synthetic
inbox, task history, learning navigation, failure and redaction checks. Four
avatar workflow tests, one avatar utility test, focused ignore/configuration
tests, JavaScript syntax checks, and a synthetic memory-recall test passed.
The full runtime regression suite passed all 248 tests. Its first run reported
one error in the new ignore test because an isolated `git init` returned 128
without exposing stderr. The updated test removes inherited Git settings and
reports stderr; it passed both separately and within the complete rerun.

An independent review must inspect the complete new history and verify the
final commit IDs before publication. The default Edge executable did not
launch in one independent host test; the headless Chromium dashboard rerun
passed. A separate headless DOM dump of the concept prototype timed out on
this host, so no new browser acceptance is claimed for that artifact. An
isolated Node DOM stub did exercise its twelve fictional entries, studio
filter, cross-studio search and zoom; the tested script matches the concept
snapshot's Git blob. No provider calls were made. The dashboard is a local
read-only view and does not establish process liveness, disclose hidden
reasoning, or authenticate users.
