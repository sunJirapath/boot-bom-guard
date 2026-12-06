# Releasing

This is the release procedure for the Maven artifacts. Releasing is a manual, owner-only task; no CI workflow
publishes, signs or tags anything.

## What a release publishes

`mvn -B -ntp -Prelease deploy` builds, signs and uploads one bundle for the **Maven reactor only**:

| Artifact | Packaging |
| --- | --- |
| `io.github.sunjirapath.bootbomguard:boot-bom-guard-parent` | `pom` |
| `io.github.sunjirapath.bootbomguard:boot-bom-guard-core` | `jar`, plus sources and javadoc jars |
| `io.github.sunjirapath.bootbomguard:boot-bom-guard-maven-plugin` | `maven-plugin`, plus sources and javadoc jars |

The upload goes to the Central Portal through `central-publishing-maven-plugin` (server id `central` in
`settings.xml`) with `autoPublish=false`, so the deployment waits in the portal until it is published by hand.

**This build does not publish the Gradle plugin.** `gradle-plugin` is built only by Gradle, is not a module of the
Maven reactor, and has no `maven-publish` or `com.gradle.plugin-publish` configuration; the release profile uploads
only the Maven artifacts above. Gradle consumers use the source composite build shown in the README.
Publishing it would need its own configuration, plugin ID ownership and credentials, and is an owner decision.

## Release guard

The `release` profile runs `maven-enforcer-plugin` in the `validate` phase, before anything is built or signed:

- `requireReleaseVersion` fails when a module's version is a `-SNAPSHOT`;
- `requireReleaseDeps` fails when a parent or a dependency (including `provided` and `test` scope) is a
  `-SNAPSHOT`. Optional dependencies are not checked by this rule; the version search in step 2 covers them.

`mvn -B -ntp -Prelease validate -Dgpg.skip` therefore fails on a normal `-SNAPSHOT` checkout and must pass on the
release commit. Normal builds (without `-Prelease`) are unchanged. The release profile's plugins are not cached by
the normal build, so this check needs network access the first time.

## Steps

1. Start from an up-to-date `main` whose CI run is green, with a clean working tree.
2. In one release commit, replace `X.Y.Z-SNAPSHOT` with `X.Y.Z` everywhere it appears: `pom.xml`, `core/pom.xml`,
   `maven-plugin/pom.xml`, `build.gradle.kts`, the plugin version in every `fixtures/maven/**/pom.xml`,
   `scripts/verify_maven.py`, `README.md` and `VERIFICATION.md`. Search for the old version string afterwards
   to catch new occurrences.
3. In the same commit, set `<tag>vX.Y.Z</tag>` inside `<scm>` in `pom.xml` so the published POM names its tag.
   (0.1.0 was tagged with `<tag>HEAD</tag>` left in place.)
4. Move the `[Unreleased]` entries in `CHANGELOG.md` under `## [X.Y.Z] - YYYY-MM-DD`.
5. Run the full verification from the README (`mvn -B -ntp install`, `python scripts/verify_maven.py`,
   `./gradlew check`) and `mvn -B -ntp -Prelease validate -Dgpg.skip`.
6. Create the annotated tag `vX.Y.Z` on the release commit. With `MAVEN_GPG_PASSPHRASE` set and the `central`
   server credentials in `settings.xml` (never in the repository), run `mvn -B -ntp -Prelease deploy`.
7. Review the deployment in the Central Portal and publish it. Confirm the artifacts resolve from Maven Central
   before announcing the release or changing the README install instructions.
8. In a follow-up commit, move to the next `-SNAPSHOT` version (same files as step 2) and restore `<tag>HEAD</tag>`.
