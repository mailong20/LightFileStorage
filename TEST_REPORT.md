# V0.5 test report
Environment: Linux / Python 3.12. Baseline: supplied V0.4 UI ZIP.
- test_core.py: PASS.
- test_security.py: PASS.
- test_templates.py: PASS (synthetic DOCX/REPX, exact bytes/hash, versioning, bad files, malicious ZIP/XML, D18 size and batch, existing image formats/PDF).
- JavaScript syntax / Python compilation: PASS.
- Actual DevExpress/CLINIC templates, Windows, UI browser interaction, concurrent load and CLINIC E2E: NOT_RUN.
- Git commit/push: BLOCKED (Windows repository/remote not available in workspace).
- Production deployment: NOT_RUN.
