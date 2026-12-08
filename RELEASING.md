# Releasing

This is the release procedure for the Maven artifacts. Releasing is an owner-only task: you prepare and tag the
release, and the `release` workflow (`.github/workflows/release.yml`) builds, signs and uploads it when the tag is
pushed. The workflow never tags, and it never clicks Publish in the portal.

## What a release publishes

`mvn -B -ntp -Prelease deploy` builds, signs and uploads one bundle for the **Maven reactor only**:

| Artifact | Packaging |
| --- | --- |
| `io.github.sunjirapath.bootbomguard:boot-bom-guard-parent` | `pom` |
| `io.github.sunjirapath.bootbomguard:boot-bom-guard-core` | `jar`, plus sources and javadoc jars |
| `io.github.sunjirapath.bootbomguard:boot-bom-guard-maven-plugin` | `maven-plugin`, plus sources and javadoc jars |

The upload goes to the Central Portal through `central-publishing-maven-plugin` (server id `central`) with
`autoPublish=false`, so the deployment waits in the portal until it is published by hand.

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
6. Create the annotated tag `vX.Y.Z` on the release commit once it is on `main`, and push it. The `release`
   workflow starts on the tag push (see "The release workflow").
7. Approve the `release` environment deployment if it has required reviewers, then review the deployment in the
   Central Portal (https://central.sonatype.com/publishing) and press Publish. Central can take from minutes to a few
   hours to show a published version: confirm that `maven-metadata.xml` under
   `https://repo1.maven.org/maven2/io/github/sunjirapath/bootbomguard/<artifact>/` lists the new version for all three
   artifacts before announcing the release or changing the README install instructions.
8. Post-release, in a follow-up commit (or pull request) after the tag: check that the `[Unreleased]` compare link in
   `CHANGELOG.md` reads `vX.Y.Z...HEAD` and that the `[X.Y.Z]` heading carries the date of the upload. Then, when the
   next change starts, move to the next `-SNAPSHOT` version (same files as step 2) and restore `<tag>HEAD</tag>`; the
   release guard rejects a `-SNAPSHOT`, so an untagged commit cannot be released by accident. Until that bump, `main`
   keeps the released version and `<tag>vX.Y.Z</tag>`, and the release guard passes on it (the workflow runs only on a
   tag push). Before bumping, note that `scripts/verify_maven.py` expects the README Maven snippet and full goal
   coordinate to name the checkout version, and its README configuration tests resolve that version from the local
   repository, so the README must move to the `-SNAPSHOT` with the POMs, or those tests must be changed to pin a
   released version that is already on Maven Central.

## The release workflow

`release.yml` runs only when the repository owner pushes a tag `v*`. It has two jobs:

1. `verify` has no secrets. It requires a plain `vX.Y.Z` tag whose commit is on the default branch, whose `pom.xml`
   `<version>` is `X.Y.Z`, whose `<scm><tag>` is `vX.Y.Z` and whose `CHANGELOG.md` has a `## [X.Y.Z]` section. It then
   runs `mvn -B -ntp -Prelease verify -Dgpg.skip` (release guard, tests, sources and javadoc jars; nothing signed).
2. `publish` runs in the `release` environment, imports the signing key and runs
   `mvn -B -ntp -Prelease deploy -DskipTests`, which signs and uploads the bundle to the Central Portal.

One-time setup, done by the owner in the repository settings (never commit these values):

- Create the environment `release` (Settings, Environments) and, if you want a manual gate on every release, add
  yourself as a required reviewer.
- Add these secrets to that environment:
  - `GPG_PRIVATE_KEY`: the armored private key used to sign (`gpg --armor --export-secret-keys KEYID`). Its public
    key must be published to a keyserver that Central checks, such as `keyserver.ubuntu.com`.
  - `GPG_PASSPHRASE`: the passphrase of that key.
  - `CENTRAL_USERNAME` and `CENTRAL_TOKEN`: the user token generated at https://central.sonatype.com/account
    (not the portal login password).

If a run fails before the upload (for example a wrong `GPG_PASSPHRASE`), fix the secret and use "Re-run failed jobs"
on the same run: the tag stays where it is. Because `autoPublish` is off, nothing becomes public until the portal's
Publish button is pressed; drop an unwanted deployment in the portal instead.

To release from a developer machine instead (for example if the workflow is unavailable), put the `central` server
credentials in `settings.xml`, set `MAVEN_GPG_PASSPHRASE` and run `mvn -B -ntp -Prelease deploy` on the tagged commit.
