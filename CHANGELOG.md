# Changelog

## V0.5 — 2026-12-29
- Add DOCX/REPX upload and revision validation; canonical MIME, unchanged bytes/hash, no inline preview.
- Bounded streaming ZIP/XML checks: CRC, required OOXML parts, path traversal, duplicate names, symlinks, encryption, macros/embeddings, DTD/entity rejection, expansion and XML complexity limits.
- Admin file type filters (additive optional extension query), type labels, upload selector and Vietnamese validation messages.
- Add synthetic integration tests. API v1, C# DTO, existing auth/permissions and D18 unchanged.
- Actual CLINIC template compatibility, Windows, browser interactions and production hardening pending.
