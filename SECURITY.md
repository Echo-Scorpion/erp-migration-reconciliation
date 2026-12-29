# Security policy

Use [GitHub’s private vulnerability form](https://github.com/Echo-Scorpion/erp-migration-reconciliation/security/advisories/new) to report a security concern. Sign in and choose **Report a vulnerability** under the repository's security tab. If the form is unavailable, request a private reporting channel in a new issue without including any details of the problem. Keep the report private until a channel is available.

Include the affected commit or package version, platform, impact and the smallest reproduction using fictional data. Never include credentials, live exports, private identifiers or captured bundles. Avoid posting details in public issues, pull requests or build logs. See [GitHub’s reporting guide](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately).

## Scope

The current source on `main` is the starting point for fixes. There is no separate maintenance branch or guaranteed backport schedule. Identify older versions if you know they are affected.

Treat exports, checkpoints, review notes and every generated bundle as sensitive. Use trusted directories with access limited to your review team. Open offline HTML only from trusted sources. Import CSV fields as text. File digests can identify changes relative to trusted originals. They cannot establish the identity of the sender or prevent replacement of an entire bundle.

A disagreement in a fictional case can go through the ordinary issue template unless it exposes a security concern.
