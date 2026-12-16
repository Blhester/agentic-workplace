# Implementation status

The runtime implements task and session state, independent reviews, local messages and receipts, employee lifecycle operations, supervised execution, and an explicitly enabled bounded response dispatcher. The organization skill supports planning and coordination.

The runtime does not provide OS sandboxing, authenticated local callers or review identities, exactly-once external effects, automatic source integration, or a hard dollar cap. A notice alone does not start an agent; an explicitly enabled task-review dispatcher can launch an eligible reviewer. See [architecture](architecture.md), [execution](execution.md), [communication](communication.md), and [automatic task reviews](automatic-task-review.md) for details.
