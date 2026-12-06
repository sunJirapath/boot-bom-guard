# Changelog

Notable changes to boot-bom-guard. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versions are those of the Maven artifacts; this build does not publish the Gradle plugin (see
[RELEASING.md](RELEASING.md)).

## [Unreleased]

### Added

- Spring Boot 3.x BOMs pass the shared version gate, with Boot 3.5.16 fixtures and tests. The tested scope is
  Boot 3.5.x and 4.x; exact 3.0–3.4 versions are accepted without a support claim, and 2.x is rejected.
- Resolution failures report a redacted cause chain (up to five causes, 300 characters each).
- `RELEASING.md` and a release-profile guard: `-Prelease` runs `maven-enforcer-plugin` (`requireReleaseVersion`,
  `requireReleaseDeps`) before anything is built or signed.
- Opt-in real-project runner `scripts/verify_real_projects.py`; its harness-only tests run in CI.

### Changed

- The plugins target a Java 17+ runtime (Java 17 bytecode).
- Gradle: `check` depends on `bootBomGuard` in the same project, whichever plugin is applied first.
- An exception that matches no resolved managed coordinate reports `UNKNOWN` and fails strict mode.
- Gradle modules selected by a rule or substitution report `UNKNOWN`, even when the selected version is aligned.
  Non-exact Boot BOM requests (ranges, dynamic versions, `latest.*`) report `UNKNOWN`.
- Maven: a snapshot Spring Boot BOM (`X-SNAPSHOT` or a timestamped version) reports `UNKNOWN` and fails strict
  mode instead of being compared with a re-resolved snapshot, which could be a different build.
- CI jobs run only when the repository owner triggers them; pull requests from forks or other authors get no CI run.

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

[Unreleased]: https://github.com/sunJirapath/boot-bom-guard/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/sunJirapath/boot-bom-guard/tree/v0.1.0
