# Implementation status

The runtime implements task and session state, independent reviews, local messages and receipts, employee lifecycle operations, supervised execution, and an explicitly enabled bounded response dispatcher. The organization skill supports planning and coordination.

The runtime does not provide OS sandboxing, authenticated local callers or review identities, exactly-once external effects, automatic source integration, or a hard dollar cap. Review notifications do not automatically start an agent. See [architecture](architecture.md), [execution](execution.md), and [communication](communication.md) for details.
