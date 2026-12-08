"""Real Maven resolution checks. Run `mvn install` first; --offline reuses Maven's cache."""
import base64
import hashlib
import http.server
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAVEN = shutil.which("mvn.cmd") or shutil.which("mvn")
OFFLINE = "--offline" in sys.argv
if OFFLINE:
    sys.argv.remove("--offline")


@contextmanager
def snapshot_repository(metadata=True, local_copy=False, boot_version="4.99.0"):
    """A file repository resolved by Maven itself; no mutable public snapshots or graph mocks."""
    identity = uuid.uuid4().hex
    group = "guard.fixture.snapshot." + identity
    bom_version = boot_version + "-guard-fixture-" + identity
    latest = "1.0-20261020.120000-2"
    older = "1.0-20261019.120000-1"
    tests = "1.0-20261021.120000-3"
    with tempfile.TemporaryDirectory(prefix="guard-snapshots-") as directory:
        repository = pathlib.Path(directory)

        def publish(group_id, artifact, version, dependencies="", management=""):
            base = "1.0-SNAPSHOT" if version.startswith("1.0-") else version
            folder = repository / group_id.replace(".", "/") / artifact / base
            folder.mkdir(parents=True, exist_ok=True)
            pom = (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                   f'<groupId>{group_id}</groupId><artifactId>{artifact}</artifactId><version>{base}</version>'
                   f'{management}<dependencies>{dependencies}</dependencies></project>')
            (folder / f"{artifact}-{version}.pom").write_text(pom, encoding="utf-8")
            with zipfile.ZipFile(folder / f"{artifact}-{version}.jar", "w"):
                pass
            return folder

        def dependency(artifact, version="1.0-SNAPSHOT", variant=""):
            return (f'<dependency><groupId>{group}</groupId><artifactId>{artifact}</artifactId>'
                    f'<version>{version}</version>{variant}</dependency>')

        variant = '<type>test-jar</type><classifier>tests</classifier>'
        managed = dependency("direct") + dependency("transitive") + dependency("direct", variant=variant)
        publish("org.springframework.boot", "spring-boot-dependencies", bom_version,
                management=f'<dependencyManagement><dependencies>{managed}</dependencies></dependencyManagement>')
        publish(group, "carrier", "1", dependencies=dependency("transitive"))
        for artifact in ("direct", "transitive"):
            folder = publish(group, artifact, older)
            publish(group, artifact, "1.0-SNAPSHOT" if local_copy else latest)
            classifier_version = "1.0-SNAPSHOT" if local_copy else tests
            with zipfile.ZipFile(folder / f"{artifact}-{classifier_version}-tests.jar", "w"):
                pass
            if metadata:
                versions = "".join(
                    f'<snapshotVersion>{classifier}<extension>{extension}</extension>'
                    f'<value>{value}</value><updated>20261021120000</updated></snapshotVersion>'
                    for extension, classifier, value in (
                        ("pom", "", "1.0-SNAPSHOT" if local_copy else latest),
                        ("jar", "", "1.0-SNAPSHOT" if local_copy else latest),
                        ("jar", "<classifier>tests</classifier>", classifier_version)))
                (folder / "maven-metadata.xml").write_text(
                    f'<metadata><groupId>{group}</groupId><artifactId>{artifact}</artifactId><version>1.0-SNAPSHOT</version>'
                    f'<versioning><lastUpdated>20261021120000</lastUpdated><snapshotVersions>{versions}</snapshotVersions>'
                    f'</versioning></metadata>', encoding="utf-8")
        for file in list(repository.rglob("*")):
            if file.is_file():
                file.with_name(file.name + ".sha1").write_text(hashlib.sha1(file.read_bytes()).hexdigest(), encoding="ascii")
        yield (f"-Dsnapshot.repository={repository.as_uri()}", f"-Dsnapshot.group={group}",
               f"-Dsnapshot.bom.version={bom_version}", "--offline", "-Daether.offline.protocols=file"), older


class MavenIntegrationTest(unittest.TestCase):
    def run_fixture(self, fixture="aligned", profile=None, fail=False, expected_failure=False, extra=()):
        self.assertIsNotNone(MAVEN, "Maven must be on PATH")
        args = [MAVEN, "-B", "-ntp", "-f", str(ROOT / "fixtures/maven" / fixture / "pom.xml"), "boot-bom-guard:check"]
        if OFFLINE:
            args.append("--offline")
        if profile:
            args.append("-P" + profile)
        if fail:
            args.append("-DbootBomGuard.failOnDrift=true")
        args.extend(extra)
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", timeout=180)
        self.assertEqual(result.returncode != 0, expected_failure, result.stdout)
        return result.stdout

    def test_aligned(self):
        self.assertIn("PASS checked=1 drift=0 unknown=0", self.run_fixture(fail=True))

    def test_boot35_aligned(self):
        out = self.run_fixture("boot35/aligned", fail=True)
        self.assertIn("BOM=org.springframework.boot:spring-boot-dependencies:3.5.16", out)
        self.assertIn("PASS checked=1 drift=0 unknown=0", out)

    def test_boot35_overrides_warn_and_fail_strict(self):
        for fixture, profile, origin in (("aligned", "direct", "DIRECT_OVERRIDE"),
                                         ("aligned", "managed", "MANAGED_OVERRIDE"),
                                         ("parent", None, "MANAGED_OVERRIDE"),
                                         ("transitive", None, "MANAGED_OVERRIDE")):
            for strict in (False, True):
                with self.subTest(fixture=fixture, profile=profile, strict=strict):
                    out = self.run_fixture("boot35/" + fixture, profile, fail=strict, expected_failure=strict)
                    self.assertRegex(out, r"DRIFT org.slf4j:slf4j-api expected=\S+ resolved=2\.0\.0 classification=" + origin)
                    self.assertNotIn("UNKNOWN ", out)
                    if fixture == "transitive":
                        self.assertIn("path=transitive", out)
                    if strict:
                        self.assertIn("policy failed", out)

    def test_boot35_allowed_drift_and_stale_exceptions(self):
        out = self.run_fixture("boot35/aligned", "allowlist", fail=True)
        self.assertIn("ALLOWED org.slf4j:slf4j-api", out)
        self.assertIn("PASS checked=1 drift=1 unknown=0", out)
        for strict in (False, True):
            out = self.run_fixture("boot35/aligned", "unmatched-exception", fail=strict, expected_failure=strict)
            self.assertIn("UNKNOWN Unmatched exception", out)
            self.assertNotIn("PASS checked=", out)

    def test_boot35_ambiguous_effective_sources_fail_closed(self):
        with snapshot_repository(boot_version="3.5.16") as (flags, _):
            for strict in (False, True):
                out = self.run_fixture("boot35/ambiguous", fail=strict, expected_failure=strict,
                                       extra=tuple(flag for flag in flags if flag != "--offline"))
                self.assertIn("UNKNOWN Ambiguous Spring Boot BOM versions:", out)
                self.assertNotIn("PASS checked=", out)

    def test_boot35_snapshot_identities_and_missing_metadata(self):
        for metadata, local_copy in ((True, False), (True, True), (False, True)):
            with snapshot_repository(metadata=metadata, local_copy=local_copy, boot_version="3.5.16") as (flags, older):
                if not metadata:
                    flags += (f"-Dsnapshot.version={older}",)
                for strict in (False, True):
                    with self.subTest(metadata=metadata, local_copy=local_copy, strict=strict):
                        out = self.run_fixture("boot35/snapshot", fail=strict,
                                               expected_failure=strict and not metadata, extra=flags)
                        if metadata:
                            self.assertIn("PASS checked=3 drift=0 unknown=0", out)
                        else:
                            self.assertIn("UNKNOWN Maven model/dependency resolution failed:", out)
                            self.assertNotIn("PASS checked=", out)

    def test_boot35_older_snapshot_timestamp_is_drift(self):
        with snapshot_repository(boot_version="3.5.16") as (flags, older):
            for strict in (False, True):
                out = self.run_fixture("boot35/snapshot", fail=strict, expected_failure=strict,
                                       extra=flags + (f"-Dsnapshot.version={older}",))
                self.assertRegex(out, r"DRIFT \S+:direct expected=\S+ resolved=" + re.escape(older))
                self.assertNotIn("UNKNOWN ", out)

    def test_explicit_override_warning(self):
        out = self.run_fixture(profile="direct")
        self.assertIn("expected=2.0.17 resolved=2.0.18 classification=DIRECT_OVERRIDE", out)
        self.assertIn("WARN checked=1 drift=1 unknown=0", out)

    def test_managed_override(self):
        self.assertIn("classification=MANAGED_OVERRIDE", self.run_fixture(profile="managed"))

    def test_transitive_override(self):
        out = self.run_fixture(fixture="transitive")
        self.assertIn("org.slf4j:slf4j-api expected=2.0.17 resolved=2.0.18", out)
        self.assertIn("classification=MANAGED_OVERRIDE", out)
        self.assertIn("path=transitive", out)

    def test_boot_parent_property_override_uses_pristine_bom(self):
        self.assertIn("expected=2.0.17 resolved=2.0.18 classification=MANAGED_OVERRIDE", self.run_fixture(fixture="parent"))

    def test_intentional_exception(self):
        out = self.run_fixture(profile="allowlist", fail=True)
        self.assertIn("ALLOWED org.slf4j:slf4j-api", out)
        self.assertIn("reason=Reviewed logging upgrade", out)
        self.assertIn("PASS checked=1 drift=1 unknown=0", out)

    def test_missing_bom(self):
        self.assertIn("UNKNOWN Missing Spring Boot BOM", self.run_fixture(fixture="missing"))

    def test_profile_override_selects_effective_bom(self):
        out = self.run_fixture(profile="profile-override", fail=True)
        self.assertIn("BOM=org.springframework.boot:spring-boot-dependencies:4.0.1", out)
        self.assertIn("PASS", out)

    def test_ambiguous_effective_sources(self):
        self.assertIn("Ambiguous Spring Boot BOM", self.run_fixture(fixture="ambiguous"))

    def test_ci_failure(self):
        self.assertIn("policy failed", self.run_fixture(profile="direct", fail=True, expected_failure=True))

    def test_readme_source_install_coordinates_match_checkout(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        snippet = readme.split("### Maven\n", 1)[1].split("```xml\n", 1)[1].split("```", 1)[0]
        plugin = ET.fromstring('<project>' + snippet + '</project>').find("build/plugins/plugin")
        namespace = "{http://maven.apache.org/POM/4.0.0}"
        parent = ET.parse(ROOT / "pom.xml").getroot()
        adapter = ET.parse(ROOT / "maven-plugin/pom.xml").getroot()
        group = parent.findtext(namespace + "groupId")
        version = parent.findtext(namespace + "version")
        artifact = adapter.findtext(namespace + "artifactId")
        self.assertEqual(group, plugin.findtext("groupId"))
        self.assertEqual(artifact, plugin.findtext("artifactId"))
        self.assertEqual(version, plugin.findtext("version"))
        self.assertIn(f'`mvn {group}:{artifact}:{version}:check`', readme)

    def test_readme_documents_text_only_ci_contract(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("No JSON, SARIF, JUnit XML or report file is emitted.", readme)
        for row in (
                "| Aligned or allowed drift (`PASS`) | 0 | 0 |",
                "| Unaccepted drift (`WARN` / `DRIFT`) | 0 | 1 |",
                "| Incomplete analysis or unmatched exception (`WARN` / `UNKNOWN`) | 0 | 1 |",
                "| Invalid guard configuration | 1 | 1 |"):
            self.assertIn(row, readme)

    def test_windows_ci_runs_full_suites(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        job = workflow.split("\n  windows:\n", 1)[1].split("\n  maven-compatibility:", 1)[0]
        for fragment in ("runs-on: windows-2025", "shell: pwsh", "-Algorithm SHA512", "-Algorithm SHA256",
                         "mvn -B -ntp install", "python scripts/verify_maven.py", "gradle --no-daemon check",
                         "python scripts/verify_install.py --gradle (Get-Command gradle.bat).Source"):
            self.assertIn(fragment, job)

    def test_readme_test_inventory_matches_sources(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        counts = {}
        for module, label in (("core", "Core"), ("maven-plugin", "Maven adapter"), ("gradle-plugin", "Gradle integrations")):
            source = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / module / "src/test").rglob("*.java"))
            counts[label] = len(re.findall(r"@Test\b", source))
            # All current parameterized cases use string ValueSource; fail if a new provider needs counting.
            values = re.findall(r'@ValueSource\(strings\s*=\s*\{([^}]*)\}\)', source)
            self.assertEqual(len(re.findall(r"@ParameterizedTest\b", source)), len(values))
            counts[label] += sum(len(re.findall(r'"[^"\n]*"', value)) for value in values)
        counts["Python Maven integrations"] = len(re.findall(r"^    def test_", pathlib.Path(__file__).read_text(encoding="utf-8"), re.M))
        counts["Total"] = sum(counts.values())
        for label, count in counts.items():
            self.assertIn(f"| {label} | {count} |", readme)

    def test_readme_configuration_honours_strict_property(self):
        self.assertIsNotNone(MAVEN, "Maven must be on PATH")
        snippet = (ROOT / "README.md").read_text(encoding="utf-8").split("### Maven\n", 1)[1]
        snippet = snippet.split("```xml\n", 1)[1].split("```", 1)[0]
        project = ET.fromstring('<project><modelVersion>4.0.0</modelVersion>'
                                '<groupId>fixture</groupId><artifactId>readme</artifactId><version>1</version>'
                                + snippet + '</project>')
        plugin = project.find("build/plugins/plugin")
        configuration = plugin.find("configuration")
        configuration.remove(configuration.find("exceptions"))
        dependencies = ET.SubElement(project, "dependencies")
        dependencies.append(ET.fromstring('<dependency><groupId>org.slf4j</groupId>'
                                         '<artifactId>slf4j-api</artifactId><version>2.0.18</version></dependency>'))
        with tempfile.TemporaryDirectory(prefix="bbg-readme-") as directory:
            pom = pathlib.Path(directory) / "pom.xml"
            ET.ElementTree(project).write(pom, encoding="utf-8")
            for strict in (False, True):
                with self.subTest(strict=strict):
                    args = [MAVEN, "-B", "-ntp", "-f", str(pom), "boot-bom-guard:check"]
                    if OFFLINE:
                        args.append("--offline")
                    if strict:
                        args.append("-DbootBomGuard.failOnDrift=true")
                    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding="utf-8", errors="replace", timeout=180)
                    self.assertEqual(int(strict), result.returncode, result.stdout)
                    self.assertIn("DRIFT org.slf4j:slf4j-api", result.stdout)
                    if strict:
                        self.assertIn("policy failed", result.stdout)

    def test_unknown_fails_ci(self):
        self.assertIn("policy failed", self.run_fixture(fixture="missing", fail=True, expected_failure=True))

    def test_blank_reason_rejected(self):
        self.assertIn("Invalid bootBomGuard exceptions", self.run_fixture(profile="invalid-exception", expected_failure=True))

    def test_verbose_graph_omits_conflict_losers(self):
        out = self.run_fixture(profile="verbose-conflict", extra=("-Daether.conflictResolver.verbose=true",))
        self.assertIn("WARN checked=2 drift=1 unknown=0", out)

    def test_unresolved_dependency_warns_and_fails_ci(self):
        # Warm only the real baseline so a nonexistent dependency fails deterministically without network access.
        self.run_fixture(fail=True)
        out = self.run_fixture(profile="unresolved", extra=("--offline",))
        self.assertIn("UNKNOWN Maven model/dependency resolution failed: DependencyResolutionException:", out)
        self.assertIn("WARN checked=0 drift=0 unknown=1", out)
        self.assertNotIn("PASS checked=", out)
        failure = self.run_fixture(profile="unresolved", fail=True, expected_failure=True, extra=("--offline",))
        self.assertIn("UNKNOWN Maven model/dependency resolution failed: ", failure)
        self.assertIn("policy failed", failure)

    def test_duplicate_normalized_exception_is_rejected(self):
        self.assertIn("Invalid bootBomGuard exceptions",
                      self.run_fixture(profile="duplicate-exception", expected_failure=True))

    def test_unmatched_exception_warns_and_fails_ci(self):
        for strict in (False, True):
            out = self.run_fixture(profile="unmatched-exception", fail=strict, expected_failure=strict)
            self.assertIn("UNKNOWN Unmatched exception (no resolved managed coordinate): guard.fixture:deleted", out)
            self.assertNotIn("PASS checked=", out)
            if strict:
                self.assertIn("policy failed", out)

    def test_timestamped_snapshots_align_in_warning_and_strict_modes(self):
        with snapshot_repository() as (flags, _):
            for strict in (False, True):
                out = self.run_fixture("snapshot", fail=strict, extra=flags)
                self.assertIn("PASS checked=3 drift=0 unknown=0", out)

    def test_snapshot_identity_without_metadata_is_unknown(self):
        with snapshot_repository(metadata=False, local_copy=True) as (flags, older):
            # Concrete requests resolve without alias metadata; the BOM alias cannot be identified.
            flags += (f"-Dsnapshot.version={older}",)
            for strict in (False, True):
                out = self.run_fixture("snapshot", fail=strict, expected_failure=strict, extra=flags)
                self.assertIn("UNKNOWN Maven model/dependency resolution failed: ", out)
                self.assertNotIn("DRIFT ", out)
                self.assertNotIn("PASS checked=", out)

    def test_non_unique_snapshot_aliases_still_align(self):
        with snapshot_repository(local_copy=True) as (flags, _):
            out = self.run_fixture("snapshot", fail=True, extra=flags)
            self.assertIn("PASS checked=3 drift=0 unknown=0", out)


class MavenSnapshotIntegrationTest(unittest.TestCase):
    """Frozen file-repository snapshots; native resolution warms the offline guard cases."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="bbg-snapshots-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.directory = pathlib.Path(cls.temporary.name)
        cls.repository = cls.directory / "repository"
        unique = uuid.uuid4().hex
        cls.group = "guard.snapshot.fixture." + unique
        cls.bom = "4.0.0-bbg-" + unique
        cls.old = "1.0-20261024.010203-1"
        cls.current = "1.0-20261025.010203-2"
        cls.other = "2.0-20261025.010203-2"

        def publish(group, name, version, resolved=None, dependencies="", packaging="jar"):
            directory = cls.repository / group.replace(".", "/") / name / version
            directory.mkdir(parents=True, exist_ok=True)
            stem = name + "-" + (resolved or version)
            (directory / (stem + ".pom")).write_text(
                '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                f'<groupId>{group}</groupId><artifactId>{name}</artifactId><version>{version}</version>'
                f'<packaging>{packaging}</packaging>{dependencies}</project>', encoding="utf-8")
            if packaging == "jar":
                with zipfile.ZipFile(directory / (stem + ".jar"), "w") as jar:
                    jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")

        def dependency(name, version=None, variant=""):
            return (f'<dependency><groupId>{cls.group}</groupId><artifactId>{name}</artifactId>'
                    + (f'<version>{version}</version>' if version else "") + variant + '</dependency>')

        for name, base, current in [("direct", "1.0-SNAPSHOT", cls.current),
                                    ("transitive", "1.0-SNAPSHOT", cls.current),
                                    ("direct", "2.0-SNAPSHOT", cls.other)]:
            for resolved in ([cls.old, current] if base == "1.0-SNAPSHOT" else [current]):
                publish(cls.group, name, base, resolved)
            directory = cls.repository / cls.group.replace(".", "/") / name / base
            entries = ''.join(f'<snapshotVersion><extension>{ext}</extension><value>{current}</value>'
                              '<updated>20261025010203</updated></snapshotVersion>' for ext in ["pom", "jar"])
            (directory / "maven-metadata.xml").write_text(
                f'<metadata><groupId>{cls.group}</groupId><artifactId>{name}</artifactId><version>{base}</version>'
                '<versioning><snapshot><timestamp>20261025.010203</timestamp><buildNumber>2</buildNumber></snapshot>'
                f'<lastUpdated>20261025010203</lastUpdated><snapshotVersions>{entries}</snapshotVersions></versioning></metadata>', encoding="utf-8")
        for version in ["1.0", "2.0"]:
            publish(cls.group, "release", version)
        variants = ['<type>java-source</type>', '<type>ejb-client</type>', '<type>pom</type>', '<type>zip</type>']
        for version in ["1.0", "2.0"]:
            publish(cls.group, "typed", version)
            folder = cls.repository / cls.group.replace(".", "/") / "typed" / version
            for suffix in ["-sources.jar", "-client.jar", ".zip"]:
                with zipfile.ZipFile(folder / ("typed-" + version + suffix), "w"):
                    pass
        (cls.repository / cls.group.replace(".", "/") / "release" / "maven-metadata.xml").write_text(
            '<metadata><groupId>' + cls.group + '</groupId><artifactId>release</artifactId>'
            '<versioning><latest>2.0</latest><release>2.0</release><versions><version>1.0</version><version>2.0</version>'
            '</versions><lastUpdated>20261025010203</lastUpdated></versioning></metadata>', encoding="utf-8")
        publish(cls.group, "relocated", "2.0")
        publish(cls.group, "legacy", "2.0", packaging="pom", dependencies=
                '<distributionManagement><relocation><groupId>' + cls.group
                + '</groupId><artifactId>relocated</artifactId><version>2.0</version></relocation></distributionManagement>')
        publish(cls.group, "bridge", "1.0", dependencies='<dependencies>' + dependency("transitive", "1.0-SNAPSHOT") + '</dependencies>')
        managed = dependency("direct", "1.0-SNAPSHOT") + dependency("transitive", "1.0-SNAPSHOT") + dependency("release", "1.0") + dependency("legacy", "1.0") + "".join(dependency("typed", "1.0", variant) for variant in variants)
        publish("org.springframework.boot", "spring-boot-dependencies", cls.bom,
                dependencies='<dependencyManagement><dependencies>' + managed + '</dependencies></dependencyManagement>', packaging="pom")
        for file in list(cls.repository.rglob("*")):
            if file.is_file():
                file.with_name(file.name + ".sha1").write_text(hashlib.sha1(file.read_bytes()).hexdigest(), encoding="ascii")
        profiles = []
        for name, artifact, version, management in [("older", "direct", cls.old, False),
                                                    ("latest", "direct", cls.current, False),
                                                    ("managed-older", "direct", cls.old, True),
                                                    ("managed-snapshot", "direct", "2.0-SNAPSHOT", True),
                                                    ("mixed", "release", "2.0", False),
                                                    ("relocation", "legacy", "2.0", False)]:
            content = '<dependencies>' + dependency(artifact, version) + '</dependencies>'
            if management:
                content = '<dependencyManagement>' + content + '</dependencyManagement>'
            profiles.append(f'<profile><id>{name}</id>{content}</profile>')
        for profile, version in [("variants-aligned", "1.0"), ("variants-override", "2.0")]:
            profiles.append('<profile><id>' + profile + '</id><dependencies>'
                            + ''.join(dependency("typed", version, variant) for variant in variants) + '</dependencies></profile>')
        system_jar = cls.repository / cls.group.replace(".", "/") / "release" / "2.0" / "release-2.0.jar"
        profiles.append('<profile><id>system</id><dependencies>' + dependency("release", "2.0",
                        '<scope>system</scope><systemPath>' + system_jar.as_posix() + '</systemPath>') + '</dependencies></profile>')
        profiles.append('<profile><id>range</id><dependencies>' + dependency("release", "[1.0,2.0]") + '</dependencies></profile>')
        (cls.directory / "pom.xml").write_text(
            '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
            '<groupId>guard.fixture</groupId><artifactId>snapshot-consumer</artifactId><version>1</version>'
            '<repositories><repository><id>bbg-frozen-snapshots</id>'
            f'<url>{cls.repository.as_uri()}</url><snapshots><enabled>true</enabled></snapshots></repository></repositories>'
            '<dependencyManagement><dependencies><dependency><groupId>org.springframework.boot</groupId>'
            f'<artifactId>spring-boot-dependencies</artifactId><version>{cls.bom}</version><type>pom</type><scope>import</scope>'
            '</dependency></dependencies></dependencyManagement><dependencies>'
            + dependency("direct") + dependency("bridge", "1.0") + dependency("release") + '</dependencies>'
            '<profiles>' + ''.join(profiles) + '</profiles></project>', encoding="utf-8")
        # File repositories still require online Resolver mode once; no public snapshot or wall-clock metadata is used.
        for profile in [None, "older", "latest", "managed-older", "managed-snapshot", "mixed", "relocation", "variants-aligned", "variants-override", "system", "range"]:
            native = cls.maven(["org.apache.maven.plugins:maven-dependency-plugin:3.10.0:resolve"], profile, offline=False)
            if native.returncode:
                raise AssertionError(native.stdout)

    @classmethod
    def maven(cls, goals, profile=None, strict=False, offline=OFFLINE):
        args = [MAVEN, "-B", "-ntp", "-f", str(cls.directory / "pom.xml")] + goals
        if profile:
            args.append("-P" + profile)
        if strict:
            args.append("-DbootBomGuard.failOnDrift=true")
        if offline:
            args.append("--offline")
        return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace", timeout=180)

    def guard(self, profile=None, strict=False, expected_exit=0):
        run = self.maven(["io.github.sunjirapath.bootbomguard:boot-bom-guard-maven-plugin:0.2.1-SNAPSHOT:check"], profile, strict)
        self.assertEqual(run.returncode, expected_exit, run.stdout)
        return run.stdout

    def test_aligned_aliases_include_direct_and_transitive_artifacts(self):
        self.assertIn("PASS checked=3 drift=0 unknown=0", self.guard(strict=True))

    def test_explicit_current_timestamp_is_the_selected_alias(self):
        self.assertIn("PASS checked=3 drift=0 unknown=0", self.guard("latest", strict=True))

    def test_explicit_older_timestamp_remains_direct_drift(self):
        out = self.guard("older")
        self.assertIn(f"expected={self.current} resolved={self.old} classification=DIRECT_OVERRIDE", out)
        self.assertIn("WARN checked=3 drift=1 unknown=0", out)
        self.guard("older", strict=True, expected_exit=1)

    def test_managed_older_timestamp_remains_managed_drift(self):
        out = self.guard("managed-older")
        self.assertIn(f"expected={self.current} resolved={self.old} classification=MANAGED_OVERRIDE", out)
        self.assertIn("WARN checked=3 drift=1 unknown=0", out)
        self.guard("managed-older", strict=True, expected_exit=1)

    def test_managed_snapshot_override_keeps_native_origin(self):
        out = self.guard("managed-snapshot")
        self.assertIn(f"expected={self.current} resolved={self.other} classification=MANAGED_OVERRIDE", out)
        self.assertIn("WARN checked=3 drift=1 unknown=0", out)
        self.guard("managed-snapshot", strict=True, expected_exit=1)

    def test_relocation_cannot_silently_drop_a_managed_coordinate(self):
        out = self.guard("relocation")
        self.assertIn("UNKNOWN Unsupported Maven dependency relocation", out)
        self.assertNotIn("PASS checked=", out)
        self.guard("relocation", strict=True, expected_exit=1)

    def test_native_types_and_implicit_classifiers_align(self):
        self.assertIn("PASS checked=7 drift=0 unknown=0", self.guard("variants-aligned", strict=True))

    def test_native_types_and_implicit_classifiers_detect_overrides(self):
        out = self.guard("variants-override")
        for suffix in ["java-source:sources", "ejb-client:client", "pom:", "zip:"]:
            self.assertIn(f"DRIFT {self.group}:typed:{suffix} expected=1.0 resolved=2.0", out)
        self.assertIn("WARN checked=7 drift=4 unknown=0", out)
        self.guard("variants-override", strict=True, expected_exit=1)

    def test_system_scope_keeps_its_declared_native_version(self):
        out = self.guard("system")
        self.assertIn(f"DRIFT {self.group}:release expected=1.0 resolved=2.0", out)
        self.guard("system", strict=True, expected_exit=1)

    def test_native_bounded_range_is_compared_to_exact_bom(self):
        out = self.guard("range")
        self.assertIn(f"DRIFT {self.group}:release expected=1.0 resolved=2.0", out)
        self.guard("range", strict=True, expected_exit=1)

    def test_parallel_reactor_checks_each_module_and_fails_only_real_drift(self):
        reactor = self.directory / "reactor"
        reactor.mkdir()
        parent = "boundary-reactor-" + uuid.uuid4().hex
        plugin = '<groupId>io.github.sunjirapath.bootbomguard</groupId><artifactId>boot-bom-guard-maven-plugin</artifactId><version>0.2.1-SNAPSHOT</version>'
        (reactor / "pom.xml").write_text(
            '<project><modelVersion>4.0.0</modelVersion><groupId>guard.fixture</groupId><artifactId>' + parent + '</artifactId><version>1</version><packaging>pom</packaging>'
            '<modules><module>aligned</module><module>drift</module><module>allowed</module></modules>'
            '<repositories><repository><id>bbg-frozen-snapshots</id><url>' + self.repository.as_uri() + '</url></repository></repositories>'
            '<dependencyManagement><dependencies><dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId><version>' + self.bom + '</version><type>pom</type><scope>import</scope></dependency></dependencies></dependencyManagement>'
            '<build><plugins><plugin>' + plugin + '</plugin></plugins></build></project>', encoding="utf-8")
        for name, version in [("aligned", "1.0"), ("drift", "2.0"), ("allowed", "2.0")]:
            module = reactor / name
            module.mkdir()
            exception = ('<build><plugins><plugin>' + plugin + '<configuration><exceptions><exception><dependency>' + self.group + ':release</dependency><reason>Reviewed reactor override</reason></exception></exceptions></configuration></plugin></plugins></build>') if name == "allowed" else ""
            (module / "pom.xml").write_text(
                '<project><modelVersion>4.0.0</modelVersion><parent><groupId>guard.fixture</groupId><artifactId>' + parent + '</artifactId><version>1</version></parent><artifactId>' + name + '</artifactId><packaging>pom</packaging>'
                '<dependencies><dependency><groupId>' + self.group + '</groupId><artifactId>release</artifactId><version>' + version + '</version></dependency></dependencies>' + exception + '</project>', encoding="utf-8")
        def run(goal, strict=False):
            args = [MAVEN, "-B", "-ntp", "--offline", "-T2", "--fail-at-end", "-f", str(reactor / "pom.xml"), goal]
            if strict:
                args.append("-DbootBomGuard.failOnDrift=true")
            return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=180)
        native = run("org.apache.maven.plugins:maven-dependency-plugin:3.10.0:tree")
        self.assertEqual(0, native.returncode, native.stdout)
        self.assertIn(self.group + ":release:jar:1.0:compile", native.stdout)
        self.assertIn(self.group + ":release:jar:2.0:compile", native.stdout)
        goal = "io.github.sunjirapath.bootbomguard:boot-bom-guard-maven-plugin:0.2.1-SNAPSHOT:check"
        warning = run(goal)
        self.assertEqual(0, warning.returncode, warning.stdout)
        self.assertEqual(4, warning.stdout.count("boot-bom-guard BOM="), warning.stdout)
        self.assertIn("PASS checked=1 drift=0 unknown=0", warning.stdout)
        self.assertIn("WARN checked=1 drift=1 unknown=0", warning.stdout)
        self.assertIn("PASS checked=1 drift=1 unknown=0", warning.stdout)
        self.assertNotIn("UNKNOWN ", warning.stdout)
        strict = run(goal, strict=True)
        self.assertEqual(1, strict.returncode, strict.stdout)
        self.assertEqual(4, strict.stdout.count("boot-bom-guard BOM="), strict.stdout)
        self.assertIn("policy failed", strict.stdout)
        self.assertIn("PASS checked=1 drift=1 unknown=0", strict.stdout)

    def test_mixed_graph_reports_only_genuine_release_drift(self):
        out = self.guard("mixed")
        self.assertIn(f"DRIFT {self.group}:release expected=1.0 resolved=2.0 classification=DIRECT_OVERRIDE", out)
        self.assertIn("WARN checked=3 drift=1 unknown=0", out)
        self.guard("mixed", strict=True, expected_exit=1)


class MavenSnapshotBomIntegrationTest(unittest.TestCase):
    """Maven records an imported snapshot BOM only by its logical -SNAPSHOT version."""

    def test_snapshot_boot_bom_fails_closed_for_pinned_and_alias_imports(self):
        with tempfile.TemporaryDirectory(prefix="bbg-snapshot-bom-") as temporary:
            root = pathlib.Path(temporary)
            repository = root / "repository"
            identity = uuid.uuid4().hex
            group = "guard.snapshot.bom." + identity
            base = "4.0.0-bbg" + identity + "-SNAPSHOT"
            older, newer = (base[:-len("SNAPSHOT")] + stamp for stamp in ("20261024.010203-1", "20261025.010203-2"))

            def dependency(version):
                return ('<dependency><groupId>' + group + '</groupId><artifactId>library</artifactId>'
                        '<version>' + version + '</version></dependency>')

            def write(folder, name, content):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / name).write_text(content, encoding="utf-8")

            for version in ("1.0", "2.0"):
                folder = repository / group.replace(".", "/") / "library" / version
                write(folder, "library-" + version + ".pom", '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                      '<groupId>' + group + '</groupId><artifactId>library</artifactId><version>' + version + '</version></project>')
                with zipfile.ZipFile(folder / ("library-" + version + ".jar"), "w") as jar:
                    jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
            # The pinned older build manages 1.0; the newer build behind the alias manages the consumer's 2.0.
            bom = repository / "org/springframework/boot/spring-boot-dependencies" / base
            for build, managed in ((older, "1.0"), (newer, "2.0")):
                write(bom, "spring-boot-dependencies-" + build + ".pom",
                      '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                      '<groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId>'
                      '<version>' + base + '</version><packaging>pom</packaging><dependencyManagement><dependencies>'
                      + dependency(managed) + '</dependencies></dependencyManagement></project>')
            write(bom, "maven-metadata.xml",
                  '<metadata><groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId>'
                  '<version>' + base + '</version><versioning><snapshot><timestamp>20261025.010203</timestamp>'
                  '<buildNumber>2</buildNumber></snapshot><lastUpdated>20261025010203</lastUpdated><snapshotVersions>'
                  '<snapshotVersion><extension>pom</extension><value>' + newer + '</value><updated>20261025010203</updated>'
                  '</snapshotVersion></snapshotVersions></versioning></metadata>')
            for file in list(repository.rglob("*")):
                if file.is_file():
                    file.with_name(file.name + ".sha1").write_text(hashlib.sha1(file.read_bytes()).hexdigest(), encoding="ascii")
            profiles = "".join(
                '<profile><id>' + profile + '</id><dependencyManagement><dependencies><dependency>'
                '<groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId>'
                '<version>' + version + '</version><type>pom</type><scope>import</scope></dependency>'
                '</dependencies></dependencyManagement></profile>'
                for profile, version in (("pinned", older), ("alias", base)))
            pom = root / "pom.xml"
            pom.write_text(
                '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                '<groupId>guard.fixture</groupId><artifactId>snapshot-bom-consumer</artifactId><version>1</version>'
                '<repositories><repository><id>bbg-snapshot-bom</id><url>' + repository.as_uri() + '</url>'
                '<snapshots><enabled>true</enabled></snapshots></repository></repositories>'
                '<dependencies>' + dependency("2.0") + '</dependencies><profiles>' + profiles + '</profiles></project>',
                encoding="utf-8")

            def maven(goal, profile, strict=False, offline=OFFLINE):
                args = [MAVEN, "-B", "-ntp", "-f", str(pom), goal, "-P" + profile]
                if strict:
                    args.append("-DbootBomGuard.failOnDrift=true")
                if offline:
                    args.append("--offline")
                return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                      encoding="utf-8", errors="replace", timeout=180)

            for profile in ("pinned", "alias"):
                # File repositories need online Resolver mode once; the frozen metadata is never refreshed remotely.
                native = maven("org.apache.maven.plugins:maven-dependency-plugin:3.10.0:resolve", profile, offline=False)
                self.assertEqual(0, native.returncode, native.stdout)
                for strict in (False, True):
                    with self.subTest(profile=profile, strict=strict):
                        run = maven("io.github.sunjirapath.bootbomguard:boot-bom-guard-maven-plugin:0.2.1-SNAPSHOT:check",
                                    profile, strict)
                        self.assertEqual(int(strict), run.returncode, run.stdout)
                        self.assertIn("UNKNOWN Unsupported snapshot Spring Boot BOM " + base, run.stdout)
                        self.assertNotIn("PASS checked=", run.stdout)
                        if strict:
                            self.assertIn("policy failed", run.stdout)


class MavenTransportIntegrationTest(unittest.TestCase):
    def test_native_mirror_and_basic_auth_keep_the_same_bom_policy(self):
        with tempfile.TemporaryDirectory(prefix="bbg-mirror-") as temporary:
            root = pathlib.Path(temporary)
            repository = root / "repository"
            identity = uuid.uuid4().hex
            group = "guard.transport." + identity
            version = "4.0.0-mirror-" + identity
            def dependency(selected):
                return '<dependency><groupId>' + group + '</groupId><artifactId>library</artifactId><version>' + selected + '</version></dependency>'
            def publish(g, name, v, body):
                folder = repository / g.replace(".", "/") / name / v
                folder.mkdir(parents=True)
                (folder / (name + "-" + v + ".pom")).write_text('<project><modelVersion>4.0.0</modelVersion><groupId>' + g + '</groupId><artifactId>' + name + '</artifactId><version>' + v + '</version>' + body + '</project>', encoding="utf-8")
                with zipfile.ZipFile(folder / (name + "-" + v + ".jar"), "w"):
                    pass
            publish("org.springframework.boot", "spring-boot-dependencies", version,
                    '<packaging>pom</packaging><dependencyManagement><dependencies>' + dependency("1") + '</dependencies></dependencyManagement>')
            for selected in ["1", "2"]:
                publish(group, "library", selected, "")
            for file in list(repository.rglob("*")):
                if file.is_file():
                    file.with_name(file.name + ".sha1").write_text(hashlib.sha1(file.read_bytes()).hexdigest(), encoding="ascii")
            hits = []
            expected_auth = "Basic " + base64.b64encode(b"fixture-user:fixture-password").decode("ascii")
            class Handler(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, directory=str(repository), **kwargs)
                def do_GET(self):
                    if self.headers.get("Authorization") != expected_auth:
                        self.send_response(401)
                        self.send_header("WWW-Authenticate", 'Basic realm="fixture"')
                        self.end_headers()
                        return
                    hits.append(self.path)
                    super().do_GET()
                def log_message(self, *args):
                    pass
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                (root / "settings.xml").write_text('<settings><mirrors><mirror><id>authenticated-fixture</id><mirrorOf>original-fixture</mirrorOf><url>http://127.0.0.1:' + str(server.server_port) + '/</url></mirror></mirrors><servers><server><id>authenticated-fixture</id><username>fixture-user</username><password>fixture-password</password></server></servers></settings>', encoding="utf-8")
                (root / "pom.xml").write_text('<project><modelVersion>4.0.0</modelVersion><groupId>guard.fixture</groupId><artifactId>transport-consumer</artifactId><version>1</version>'
                    '<repositories><repository><id>original-fixture</id><url>https://unused.invalid/mirror-required</url></repository></repositories>'
                    '<dependencyManagement><dependencies><dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-dependencies</artifactId><version>' + version + '</version><type>pom</type><scope>import</scope></dependency></dependencies></dependencyManagement><dependencies>' + dependency("2") + '</dependencies></project>', encoding="utf-8")
                def run(goal, strict=False, offline=False):
                    args = [MAVEN, "-B", "-ntp", "-s", str(root / "settings.xml"), "-f", str(root / "pom.xml"), goal]
                    if strict: args.append("-DbootBomGuard.failOnDrift=true")
                    if offline: args.append("--offline")
                    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=180)
                native = run("org.apache.maven.plugins:maven-dependency-plugin:3.10.0:resolve")
                self.assertEqual(0, native.returncode, native.stdout)
                self.assertTrue(hits, "Native Maven did not reach authenticated mirror")
                self.assertIn(group + ":library:jar:2:compile", native.stdout)
                goal = "io.github.sunjirapath.bootbomguard:boot-bom-guard-maven-plugin:0.2.1-SNAPSHOT:check"
                for strict in [False, True]:
                    result = run(goal, strict=strict, offline=OFFLINE)
                    self.assertEqual(int(strict), result.returncode, result.stdout)
                    self.assertIn("DRIFT " + group + ":library expected=1 resolved=2", result.stdout)
                    self.assertIn("WARN checked=1 drift=1 unknown=0", result.stdout)
                    self.assertNotIn("fixture-password", result.stdout)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
