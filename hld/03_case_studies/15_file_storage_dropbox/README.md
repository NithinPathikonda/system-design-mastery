# System Design: Cloud File Storage & Sync (Dropbox / Google Drive)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a cloud file storage and cross-device sync service supporting large files, delta uploads, offline edits, and shared folders."

## Try it first (45 min)
1. Why split files into fixed or content-defined chunks (4 MB) instead of uploading whole files?
2. How does content-addressed chunk storage enable deduplication without risking cross-tenant data leaks?
3. How do you detect and resolve offline edit conflicts when two laptops edit the same file?
4. Why must file bytes never pass through your metadata API servers?

Then compare with [design.md](./design.md).
