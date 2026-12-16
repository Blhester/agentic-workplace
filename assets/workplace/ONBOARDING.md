# Avatar onboarding and personalization

This is an artist-operated workflow for registered employees. A hire is a separate authorized organization operation; neither this guide nor the art utility hires anyone. The dashboard uses the generic existing artwork until an approved custom avatar is available. Request scanning, artist work, fulfillment and review are explicit operations: the art utility does not monitor hires, send messages, make assignments or approve itself.

## Request and choose

1. An operator uses the avatar workflow to scan registered active employees for missing artwork, or an eligible requester creates a personalization request with the employee's actual delivered notes. Consult `docs/avatar_workflow/` for the supported commands and authorization. A scan does not prove an employee expressed a preference. List pending artist requests with the command below; use the actual returned request ID, employee ID, registered display name and notes. Follow the organization's inbox/receipt process for separately delivered requests. Do not invent preferences or infer appearance from the employee's name or role.
2. Check the request ID and whether a custom appearance was actually specified. The utility below accepts optional six-digit hex colors for hair, skin, coat and accent. Translate only clear requests into corresponding options; for absent or ambiguous information use its neutral generic illustration colors, or request clarification through the supported communication workflow. The colors are artistic defaults, not a claim about the employee or their preferences. If a requested shape, hairstyle, accessory or animation cannot be achieved with the current template, adapt a new original asset and review the result, or explicitly hand off the limitation; do not silently claim it was implemented. Keep requests and approvals in the workflow rather than in the manifest.

The existing original templates are `generate.py` and `fulfill_avatar.py`. Both use the same geometric 32 × 48 artwork, with transparent SVG backgrounds and reduced-motion CSS. They contain no third-party graphics, scripts or external resources. Their source and original output are dedicated under CC0 1.0 as described in [README.md](README.md); verify any later external contributions separately. Retain the source and a record of the request and approvals. Add only licensed material.

## Create and submit

The following commands assume the repository root and PowerShell. Replace placeholders with actual values from the pending request; consult the implementation documentation for any updated invocation. Use `--organization organization` for this repository and `--assets assets/workplace` for its local art root.

```powershell
python -m agentic_workplace.avatar_workflow --organization organization --assets assets/workplace list --artist ARTIST_ID --status pending
python assets/workplace/fulfill_avatar.py --request-id REQUEST_ID --name "Registered display name"
python -m agentic_workplace.avatar_workflow --organization organization --assets assets/workplace fulfill --request REQUEST_ID --artist ARTIST_ID --asset avatars/REQUEST_ID-idle.svg
python -m agentic_workplace.avatar_workflow --organization organization --assets assets/workplace approve --request REQUEST_ID --reviewer owner
```

For an explicitly requested supported color, append for example `--coat '#456789'` to the generator invocation. The tool prints its relative path and SHA-256; record those with the handoff and compare them with the fulfillment record. It creates the request-specific file exclusively, refuses to overwrite an existing file, and does not touch `manifest.json`. Do not overwrite or change bytes already submitted or approved; arrange a new request and asset for a revision. Treat the final command as a separate reviewer action, not an instruction for an artist to approve their own work.

Before submission, check that the output parses as standalone SVG with `viewBox="0 0 32 48"`, has an appropriate accessible label, contains no scripts or external resources, and preserves the reduced-motion rule. Review the appearance at useful scale. Ensure the request ID and employee agree with the runtime request, and the source/provenance are documented. The fulfillment workflow records the asset path and content hash; the separate reviewer must approve it before it can be selected. The local dashboard checks the approved file and hash and uses existing manifest or generic art if it is missing, invalid, or changed. Refresh/reconnect the dashboard after approval if necessary. Visual appearance does not indicate real activity.

This utility creates the currently displayed idle artwork only. Working and walking art are optional future event-driven poses and should not be presented as observed behavior without an appropriate event source. Custom hairstyles/accessories and directional animation require manual source work; the current template is not a full avatar editor.

## Safe rehearsal

Test with an isolated temporary art root and fictional request ID; never insert a test person into the live organization. For example:

```powershell
$avatarTestRoot = Join-Path ([System.IO.Path]::GetTempPath()) ([System.Guid]::NewGuid().ToString())
python assets/workplace/fulfill_avatar.py --art-root $avatarTestRoot --request-id fixture-42 --name "Fixture" --coat '#456789'
```

Inspect the emitted SVG and hash in that temporary directory; repeating the same command must refuse to overwrite it. Use an isolated organization/database fixture for testing the separate request and approval workflow. This rehearsal creates no live hire or active dashboard avatar.
