# Owner lifecycle behavior contracts

These are proposed versioned operation contracts, not implemented API endpoints. Establish route names in a contract-first implementation and keep existing API shapes backward compatible.

| Surface | Input and prerequisites | Observable result |
|---|---|---|
| Wizard | Typed profile choices, bounded inputs, operation key and authorized local scope | Validated plan and, after owner starts generation, attempt ID, stage and local preview reference; conflict on reused ID with different request; unauthorized or canceled private preview no longer loads; cancel/retry targets only the owning attempt. Two same-host previews must maintain separate authorization and CSRF state in a single browser context. Revocation of one scope must not sign out the other. |
| Site release | Site, expected active revision, candidate digest and current explicit approval | Stable release ID, resulting active revision or retryable failure/conflict; no partially visible manifest. Public route and cache use one revision for page, metadata, navigation and redirect. |
| Lead action | Site, submission, expected version and typed assignment/note/status change | Updated version or conflict, authorized redacted history; revoked assignees lose access immediately and the item returns to the unassigned queue. |
| Composer | Site, draft version and ordered references to registered blocks | New draft version or validation/conflict; no public mutation. |
| SEO | Site, draft version, local URLs and approved presentation overrides | Validated metadata/redirect draft or field error; visibility follows release activation. The same normalizer handles canonical and source/target paths; accept same-site path only, reject reserved paths and encoded unsafe separators or cross-origin targets. |
| Health | Authorized site and filters | Bounded redacted records plus source and freshness; never a route for probing a supplied destination. Empty or partially checked does not become healthy. |

Failures use typed unauthorized/unavailable, validation, conflict, retryable and terminal outcomes without raw internals. Do not return another site's existence to an unauthorized caller. Revalidate actual request ownership and required permissions at the moment a durable write or activation happens.
