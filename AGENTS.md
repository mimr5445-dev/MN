# MN Repository Rules

- The product name is MN. The command prefix and Python package are `mn`.
- Keep this repository limited to the MN system, its required source, tests, and installation instructions.
- Do not add chat transcripts, progress diaries, one-off project files, screenshots, generated reports, speculative notes, or temporary artifacts.
- Implement capabilities in the system source under `mn/`; do not create project-specific behavior in the core.
- Keep host-project runtime state under `.mn/`. Never commit a live project's `.mn/` state database.
- Preserve backward compatibility for persisted data. Add explicit schema migrations when the database schema changes.
- Keep runtime dependencies at zero unless a reviewed capability cannot reasonably be implemented with the standard library.
- Every behavior change requires automated tests. Run the full test suite before release.
- Do not claim a capability is implemented until code and tests demonstrate it.
- Update the package version for releases and keep installation instructions aligned with the actual CLI.
- The portable integration payload is the `mn/` package directory. Repository-only tests and installation files are not copied into host projects.
