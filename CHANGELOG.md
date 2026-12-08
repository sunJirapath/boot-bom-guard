# Changelog

Notable changes to boot-bom-guard. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versions are those of the Maven artifacts; this build does not publish the Gradle plugin (see
[RELEASING.md](RELEASING.md)).

## [Unreleased]

## [0.2.0] - 2026-12-08

Prepared on 2026-12-06; the release workflow uploaded it to the Central Portal on 2026-12-08, which is the date used here.

Behaviour changes to check before upgrading from 0.1.0:

- **A snapshot Spring Boot BOM now fails closed (Maven).** A BOM version that is `X-SNAPSHOT` or timestamped reports
  `UNKNOWN` and fails strict mode. In 0.1.0 a project importing a pinned older snapshot build was compared against
  the newest one and could print `PASS`, so a build that passed before can fail now. Use a release Spring Boot BOM.
- Resolver-style `group:artifact:jar:version` coordinates whose artifact id contains a credential word (for example
  `spring-security-oauth2-authorization-server:jar:7.0.1`) now keep their version readable in diagnostics instead
  of being redacted. Dotted credential keys such as `repository.password:value` are now redacted rather than
  mistaken for coordinates.
- The plugins now target Java 17 bytecode (0.1.0 used Java 21), so they run on a Java 17+ runtime.

### Added

- Spring Boot 3.x BOMs pass the shared version gate, with Boot 3.5.16 fixtures and tests. The tested scope is
  Boot 3.5.x and 4.x; exact 3.0–3.4 versions are accepted without a support claim, and 2.x is rejected.
- Resolution failures report a redacted cause chain (up to five causes, 300 characters each).
- `RELEASING.md` and a release-profile guard: `-Prelease` runs `maven-enforcer-plugin` (`requireReleaseVersion`,
  `requireReleaseDeps`) before anything is built or signed.
- A tag-triggered `release` workflow (`.github/workflows/release.yml`): the repository owner pushes `vX.Y.Z`, it
  verifies the tag and builds, then signs and uploads the Maven artifacts to the Central Portal for a manual Publish.
- Opt-in real-project runner `scripts/verify_real_projects.py`; its harness-only tests run in CI.
- Core unit tests for determinism, robustness, scale and security boundaries (`DeterminismTest`, `RobustnessTest`,
  `ScaleTest`, `SecurityBoundaryTest`), and a JaCoCo coverage report for the core module (`mvn verify`).
- CI lanes for Java 17 and Windows.

### Changed

- The plugins target a Java 17+ runtime (Java 17 bytecode).
- Gradle: `check` depends on `bootBomGuard` in the same project, whichever plugin is applied first.
- An exception that matches no resolved managed coordinate reports `UNKNOWN` and fails strict mode.
- Gradle modules selected by a rule or substitution report `UNKNOWN`, even when the selected version is aligned.
  Non-exact Boot BOM requests (ranges, dynamic versions, `latest.*`) report `UNKNOWN`.
- Maven: a snapshot Spring Boot BOM (`X-SNAPSHOT` or a timestamped version) reports `UNKNOWN` and fails strict
  mode instead of being compared with a re-resolved snapshot, which could be a different build.
- The Linux and macOS CI jobs download the pinned Maven distribution from the Apache Archive.
- CI jobs run only when the repository owner triggers them; pull requests from forks or other authors get no CI run.
- Removed the audit and performance reports (`ADVERSARIAL-AUDIT.md`, `PERFORMANCE.md`, benchmark scripts) and
  refreshed README, DESIGN and VERIFICATION to match the current behaviour and test counts.

### Fixed

- The README Maven example no longer overrides `-DbootBomGuard.failOnDrift`.
- Redaction: dotted credential keys, including acronym forms (`repository.password:value`,
  `repo.DBPassword:value`), are no longer kept as dependency coordinates; XML secret elements are redacted when they
  carry attributes, CDATA, comments or child markup.
- Redaction no longer takes quadratic time when a credential word is followed by a long run of whitespace
  (`"password" + 100,000 spaces` took over a minute; it is now linear).
- Redaction covers namespace-prefixed XML secret elements (`<cfg:password>…</cfg:password>`), and no longer hides
  the version of a Resolver coordinate whose artifact id contains a credential word
  (`org.springframework.security:spring-security-oauth2-authorization-server:jar:7.0.1`).
- `scripts/verify_real_projects.py` rejects POMs that declare a DOCTYPE or ENTITY in UTF-16, not only in
  ASCII-compatible encodings.

## [0.1.0] - 2026-10-29

Tagged `v0.1.0`. Changes up to this version are not listed here.

[Unreleased]: https://github.com/sunJirapath/boot-bom-guard/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/sunJirapath/boot-bom-guard/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/sunJirapath/boot-bom-guard/tree/v0.1.0
