# Automatic task reviews

The optional task-review dispatcher starts independent, designated employee
reviewers for current task submissions. It does not respond to ordinary messages,
perform learning reviews, or decide for the owner. It only consumes actual task
review requests, and one attempt is recorded per submission and reviewer. It is
separate from the ordinary message dispatcher and disabled until explicitly run.

The reviewer receives bounded company, employee and project instructions, the
task, submitted evidence and relevant available memories. It can read declared
text deliverables and record an accept, reject or defer decision. It cannot run
tests, browse arbitrary files or inspect binary images. It must defer when the
available evidence cannot support a decision. Reviews may therefore remain blocked
for a human or a capable host reviewer; a notice is not proof of a decision.

## Bind host submissions

Commit the declared deliverables in a worktree of the project source repository,
then supply its absolute path to the existing submission command:

```text
submit --session SESSION --evidence-file EVIDENCE --artifact-worktree ABSOLUTE_WORKTREE_PATH
```

The runtime checks that each declared deliverable is tracked, clean against HEAD,
in scope, and not reached through a symlink. It records the commit and fingerprints
the committed blobs in the same transaction as the submission. Git's normal text
checkout conversion is supported. Existing host submissions without that binding
cannot be reconstructed from free-form notes and require manual review. API runner
submissions use their validated task worktree; its artifacts are checked again
before a decision but filesystem reads are not an atomic security boundary.

## Run and monitor

Use the same `org.py --root ORGANIZATION` command prefix as other organization
operations. Configure an execution profile and its model and API key in the
service process environment. Do not put keys on the command line. Starting the
service may incur provider costs; configured model, request and per-review limits
apply, but these are not a monetary spending guarantee.

```text
review-dispatch-run --enable --profile openai --max-seconds 3600 --max-dispatches 10
review-dispatch-status
review-dispatch-stop
```

The first command runs in the foreground for at most the indicated seconds and
attempt count. For a long-running process, use `--max-seconds 0`; its
`--max-dispatches` becomes a rolling hourly provider-attempt cap (1–100); blocked
preflight attempts do not consume it. Preflight scans are also capped at 1,000
attempts per hour. Run that command
under a suitable process manager with inherited environment, and monitor its
status. On Windows an operator may use `Start-Process -WindowStyle Hidden` with
explicit executable, working directory, arguments and environment. A machine
restart does not automatically restart this process. A running status is a stored
lease, not a heartbeat or proof the process is still alive.

Stop requests fence review decisions, but cannot cancel an already outstanding
provider call. If the service crashes, inspect its PID and ensure the old process
has actually stopped before `review-dispatch-recover`. Recovery fails closed for
an alive or indeterminate PID; interrupted attempts remain failed. Inspect the
reason and current submission before any explicit operator retry:

```text
review-dispatch-retry --submission ID --reviewer EMPLOYEE --reason "reason for retry"
```

Blocked and failed attempts never retry automatically. Review results are real
organization decisions and create the existing durable handoff messages. If a
request acknowledgement fails after a decision, the attempt reports this; it
does not undo or fabricate the decision. The status command shows recent attempt
outcomes and available usage counts. Review requests for the human owner stay
manual. Missing membership, capacity, credentials, source bindings, required
context, or sufficient evidence can prevent or delay automatic review.

## Windows sign-in startup

To start the continuous dispatcher automatically when this Windows user signs
in, an operator can register a Task Scheduler job. Run the following PowerShell
as that user after installing the checkout and configuring its
provider profile. Set the following variables for the local installation. The action contains no credentials; configure the API key and model in
the user's environment and sign in again so the scheduled process can inherit
them. Check presence without printing either value. Never put secrets in this
script or in task arguments.

```powershell
$checkout = (Resolve-Path '.').Path
$python = Join-Path $checkout '.venv\Scripts\python.exe'
$organization = Join-Path $checkout 'organization'
$launcher = Join-Path $checkout 'skills\org\scripts\org.py'
if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or
    -not (Test-Path -LiteralPath $launcher -PathType Leaf) -or
    -not (Test-Path -LiteralPath $organization -PathType Container)) {
    throw 'Workplace installation paths are missing.'
}
if (-not $env:OPENAI_API_KEY -or -not $env:WORKPLACE_OPENAI_MODEL) {
    throw 'Provider environment is unavailable in this session.'
}
$arguments = '"{0}" --workplace "{1}" --organization "{2}" review-dispatch-run --enable --profile openai --max-seconds 0 --max-dispatches 10' -f $launcher, $checkout, $organization
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $checkout
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
Register-ScheduledTask -TaskName 'Agentic Workplace Task Reviews' -Action $action -Trigger $trigger -Principal $principal -Settings $settings
Start-ScheduledTask -TaskName 'Agentic Workplace Task Reviews'
```

Check `review-dispatch-status` after starting; successful registration does not
prove the process started or has credentials. The task runs only while the user
is signed in and the computer is awake; it is not a system service. A crash or
forced termination can leave the singleton lease requiring the manual recovery
described above. Task Scheduler registration and provider connectivity must be
verified on the target machine; the offline test suite does not verify them.
Disable or unregister the scheduled task separately when retiring the service.
