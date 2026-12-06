package io.github.bootbomguard.core;

import org.junit.jupiter.api.Test;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.*;

class RedactTest {
    @Test void redactsUrlCredentialsAndCommonSecrets() {
        String cause = Redact.cause(new RuntimeException(
                "https://user:pw@repo.example.com/x token=abc123 password: hunter2 Authorization: Bearer xyz"));
        assertTrue(cause.contains("https://***@repo.example.com/x"), cause);
        for (String secret : new String[]{"user", "pw", "abc123", "hunter2", "xyz"})
            assertFalse(cause.contains(secret), cause);
        assertTrue(cause.contains("token=***"), cause);
        assertTrue(cause.contains("password=***"), cause);
        assertTrue(cause.contains("Authorization=***"), cause);
    }

    @Test void redactsSecretsGluedToOtherNameCharacters() {
        String[][] cases = {
                {"access_token=abc123", "abc123", "access_token"},
                {"client_secret=s3cr3t", "s3cr3t", "client_secret"},
                {"secret_access_key=AKIAXYZ", "AKIAXYZ", "secret_access_key"},
                {"X-Api-Key: k9k9", "k9k9", "X-Api-Key"},
                {"db_password=pw77", "pw77", "db_password"},
                {"{\"password\":\"hunter9\"}", "hunter9", "password"}
        };
        for (String[] testCase : cases) {
            String cause = Redact.cause(new RuntimeException(testCase[0]));
            assertFalse(cause.contains(testCase[1]), cause);
            assertTrue(cause.contains(testCase[2]), cause);
        }
    }

    @Test void redactsBasicAuthorizationAndQuotedSecrets() {
        String cause = Redact.cause(new RuntimeException(
                "Authorization: Basic dXNlcjpwYXNz password=\"alpha beta\" token='gamma delta' {\"secret\":\"epsilon zeta\"}"));
        for (String secret : new String[]{"dXNlcjpwYXNz", "alpha", "beta", "gamma", "delta", "epsilon", "zeta"})
            assertFalse(cause.contains(secret), cause);
        for (String key : new String[]{"Authorization", "password", "token", "secret"})
            assertTrue(cause.contains(key + "=***"), cause);
    }

    @Test void redactsEscapedAndUnterminatedQuotedSecrets() {
        for (String message : new String[]{
                "password=\"alpha \\\"beta\\\" gamma\"",
                "password='alpha \\'beta\\' gamma'",
                "password=\"alpha beta",
                "password='alpha beta\\"}) {
            String cause = Redact.cause(new RuntimeException(message));
            assertTrue(cause.contains("password=***"), cause);
            for (String secret : new String[]{"alpha", "beta", "gamma"})
                assertFalse(cause.contains(secret), cause);
        }
    }

    @Test void truncatesSanitizedMessagesAtThreeHundredCharacters() {
        String cause = Redact.cause(new IllegalArgumentException("x".repeat(301)));
        String message = cause.substring(cause.indexOf(": ") + 2);
        assertEquals(303, message.length());
        assertTrue(message.endsWith("..."));
    }

    @Test void includesAtMostFiveCausesAndStopsOnCycles() {
        Throwable root = new IllegalStateException("root");
        Throwable middle = new IllegalArgumentException("middle", root);
        String chain = Redact.cause(new RuntimeException("top", middle));
        assertTrue(chain.indexOf("RuntimeException") < chain.indexOf("IllegalArgumentException"), chain);
        assertTrue(chain.indexOf("IllegalArgumentException") < chain.indexOf("IllegalStateException"), chain);

        Throwable nine = new RuntimeException("0");
        for (int i = 1; i < 9; i++) nine = new RuntimeException(Integer.toString(i), nine);
        String bounded = Redact.cause(nine);
        assertEquals(5, bounded.split(" <- caused by ", -1).length, bounded);
        assertTrue(bounded.endsWith("RuntimeException: 4"), bounded);

        CyclicException a = new CyclicException("a");
        CyclicException b = new CyclicException("b");
        a.next = b;
        b.next = a;
        assertEquals("CyclicException: a <- caused by CyclicException: b", Redact.cause(a));
    }

    @Test void handlesMissingMessagesNullInputAndControlCharacters() {
        assertEquals("IllegalStateException", Redact.cause(new IllegalStateException()));
        assertEquals("unknown", Redact.cause(null));
        String cause = Redact.cause(new RuntimeException("line1\nline2\u0001\u2028end"));
        assertFalse(cause.contains("\n"), cause);
        assertFalse(cause.contains("\u0001"), cause);
        assertFalse(cause.contains("\u2028"), cause);
        assertTrue(cause.contains("line1 line2\\u0001 end"), cause);
    }

    @Test void preservesHarmlessMessages() {
        assertEquals("RuntimeException: Could not find artifact g:a:jar:1",
                Redact.cause(new RuntimeException("Could not find artifact g:a:jar:1")));
    }

    @Test void preservesSecretLikeCoordinatesWithVersions() {
        for (String coordinate : new String[]{
                "org.springframework.boot:spring-boot-starter-oauth2-authorization-server 1.5.0",
                "org.springframework.security:spring-security-token 2.3.4",
                "com.example:db-password-provider 4.0.0"})
            assertEquals(coordinate, Guard.safe(coordinate));
    }

    @Test void doesNotRedactSecretLikeKeysFollowedBySpaceAndVersion() {
        for (String diagnostic : new String[]{"token 1.5.0", "password 1.5.0"}) {
            assertEquals(diagnostic, Guard.safe(diagnostic));
            assertFalse(Guard.safe(diagnostic).contains("=***"));
        }
    }

    @Test void continuesRedactingExplicitSchemesQuotedXmlAndUserInfoSecrets() {
        String[] cases = {
                "password=hunter2",
                "Authorization: Bearer bearerCredential",
                "Authorization: Basic basicCredential==",
                "Bearer standaloneCredential",
                "api_key: apiCredential",
                "password=\"escaped \\\"credential\\\" value\"",
                "password=\"unterminated credential",
                "<password>xmlCredential</password>",
                "https://user:urlCredential@host/path",
                "user:bareCredential@host"
        };
        String[] credentials = {
                "hunter2", "bearerCredential", "basicCredential==", "standaloneCredential", "apiCredential",
                "credential", "credential", "xmlCredential", "urlCredential", "bareCredential"
        };
        for (int i = 0; i < cases.length; i++) {
            String output = Redact.text(cases[i]);
            assertFalse(output.contains(credentials[i]), output);
            assertTrue(output.contains("***"), output);
        }
    }

    @Test void repeatedBareSecretLikeKeysCompleteWithoutBacktracking() {
        String input = "token ".repeat(100_000);
        assertTimeoutPreemptively(Duration.ofSeconds(2), () -> assertEquals(input, Redact.text(input)));
    }

    @Test void dottedCredentialKeysAreNotExemptedAsCoordinates() {
        assertEquals("RuntimeException: Could not transfer: repository.password=***",
                Redact.cause(new RuntimeException("Could not transfer: repository.password:repoCredential1")));
        String[][] cases = {
                {"repository.password:secret", "repository.password=***"},
                {"x.token:abc", "x.token=***"},
                {"repo.db-password:dbCredential:1.0", "repo.db-password=***"},
                {"github.accessToken:ghCredential", "github.accessToken=***"},
                {"nexus.apiKey:apiCredential 1.0", "nexus.apiKey=*** 1.0"},
                {"com.example:password:artifactCredential", "com.example:password=***"},
                {"repository.2password:repoCredential1", "repository.2password=***"},
                {"repo.password2:repoCredential1", "repo.password2=***"}
        };
        for (String[] testCase : cases) assertEquals(testCase[1], Redact.text(testCase[0]), testCase[0]);
        for (String word : new String[]{"password", "passwd", "token", "secret", "authorization", "bearer", "api-key"})
            assertEquals("repository.oauth2" + word + "=***", Redact.text("repository.oauth2" + word + ":repoCredential1"));
    }

    @Test void genuineCoordinatesWithSecretLikeSegmentsStayReadable() {
        for (String coordinate : new String[]{
                "org.springframework.boot:spring-boot-dependencies:3.5.0",
                "io.jsonwebtoken:jjwt-api:0.12.6",
                "io.jsonwebtoken:jjwt-api 0.12.6",
                "com.amazonaws.secretsmanager:aws-secretsmanager-jdbc:2.0.2",
                "org.springframework.security:spring-security-token:2.3.4",
                "com.password4j:password4j:1.8.2",
                "Unresolved Boot-managed baseline for com.password4j:password4j",
                "Unresolved Boot-managed baseline for io.jsonwebtoken:jjwt-api"})
            assertEquals(coordinate, Guard.safe(coordinate));
    }

    @Test void credentialsAfterACoordinateAreStillRedacted() {
        assertEquals("com.example:artifact password=***", Redact.text("com.example:artifact password=abc"));
        assertEquals("io.jsonwebtoken:jjwt-api:0.12.6 token=***", Redact.text("io.jsonwebtoken:jjwt-api:0.12.6 token=abc"));
    }

    @Test void manyCoordinatesFollowedByManySecretsStayLinear() {
        String input = "a.b:c:1 ".repeat(20_000) + "token=x ".repeat(20_000);
        String expected = "a.b:c:1 ".repeat(20_000) + "token=*** ".repeat(20_000);
        assertTimeoutPreemptively(Duration.ofSeconds(5), () -> assertEquals(expected, Redact.text(input)));
    }

    @Test void redactsXmlSecretsWithAttributesCdataAndComments() {
        String[][] cases = {
                {"<password encrypted=\"false\">attrCredential</password>", "<password encrypted=\"false\">***</password>"},
                {"<password><![CDATA[cdataCredential]]></password>", "<password>***</password>"},
                {"<token><![CDATA[a<b]]>tailCredential</token>", "<token>***</token>"},
                {"<apiKey><!-- note -->commentCredential</apiKey>", "<apiKey>***</apiKey>"},
                {"<secret><![CDATA[openCredential", "<secret>***"},
                {"<password/> <passwordHint>visible</passwordHint>", "<password/> <passwordHint>***</passwordHint>"},
                {"<password/> visible", "<password/> visible"}
        };
        for (String[] testCase : cases) assertEquals(testCase[1], Redact.text(testCase[0]), testCase[0]);
    }

    @Test void unterminatedXmlSecretMarkupStaysLinear() {
        for (String input : new String[]{
                "<password ".repeat(50_000),
                "<password><![CDATA[" + "]".repeat(100_000),
                "<password><!--" + "-".repeat(100_000),
                "<password a=\"" + "x".repeat(100_000)})
            assertTimeoutPreemptively(Duration.ofSeconds(2), () -> Redact.text(input));
    }

    @Test void quotedAttributesAndInteriorMarkupDoNotExposeXmlSecrets() {
        String[][] cases = {
                {"<password hint=\"/>\">quotedCredential</password> visible", "<password hint=\"/>\">***</password> visible"},
                {"<password hint='/>'>quotedCredential</password> visible", "<password hint='/>'>***</password> visible"},
                {"<password><?p?>piCredential</password>", "<password>***</password>"},
                {"<password><?p </password>?>piCredential</password>", "<password>***</password>"},
                {"<token><value>childCredential</value></token> visible", "<token>***</token> visible"},
                {"<password a=\">loneQuoteCredential</password>", "<password a=\">***</password>"},
                {"<secret>openCredential <b>more", "<secret>***"},
                {"<password hint=\"x\"/> visible", "<password hint=\"x\"/> visible"}
        };
        for (String[] testCase : cases) assertEquals(testCase[1], Redact.text(testCase[0]), testCase[0]);
        for (String input : new String[]{
                "<password a=\"".repeat(30_000),
                "<password>" + "</password".repeat(30_000),
                "<token>" + "<".repeat(100_000),
                "<password><?" + "?".repeat(100_000)})
            assertTimeoutPreemptively(Duration.ofSeconds(2), () -> Redact.text(input));
    }

    @Test void acronymPrefixedCredentialKeysAreNotExemptedAsCoordinates() {
        assertEquals("repository.DBPassword=***", Redact.text("repository.DBPassword:repoCredential"));
        assertEquals("repo.APIToken=***", Redact.text("repo.APIToken:repoCredential"));
        assertEquals("repository.DBPASSWORD=***", Redact.text("repository.DBPASSWORD:repoCredential"));
        assertEquals("repo.APITOKENS=***", Redact.text("repo.APITOKENS:repoCredential"));
        for (String coordinate : new String[]{"com.example.APITokenizer:artifact:1.0", "com.example.XTOKENIZER:artifact:1.0"})
            assertEquals(coordinate, Guard.safe(coordinate));
    }

    // A long whitespace run after a credential word must not be rescanned once per separator alternative.
    @Test void longWhitespaceAfterCredentialWordsStaysLinear() {
        String spaces = " ".repeat(100_000);
        String[][] cases = {
                {"password" + spaces, "password" + spaces},
                {"password" + spaces + "visible", "password" + spaces + "visible"},
                {"token\"" + spaces, "token\"" + spaces},
                {"bearer" + spaces + "bearerCredential", "bearer=***"},
                {"token" + spaces + "Bearer bearerCredential", "token=***"},
                {"password" + spaces + "=" + spaces + "spacedCredential", "password=***"},
        };
        for (String[] c : cases)
            assertEquals(c[1], assertTimeoutPreemptively(Duration.ofSeconds(2), () -> Redact.text(c[0])));
    }

    @Test void namespacePrefixedXmlSecretElementsAreRedacted() {
        String[][] cases = {
                {"<cfg:password>prefixedCredential</cfg:password>", "<cfg:password>***</cfg:password>"},
                {"<s:token id=\"1\">prefixedCredential</s:token> visible", "<s:token id=\"1\">***</s:token> visible"},
                {"<a.b-c:apiKey><![CDATA[prefixedCredential]]></a.b-c:apiKey>", "<a.b-c:apiKey>***</a.b-c:apiKey>"},
                {"<cfg:password>prefixedCredential", "<cfg:password>***"},
        };
        for (String[] c : cases) assertEquals(c[1], Redact.text(c[0]));
        assertFalse(Redact.cause(new RuntimeException("<cfg:password>prefixedCredential</cfg:password>"))
                .contains("prefixedCredential"));
        for (String input : new String[]{"<a:password ".repeat(50_000), "<a:password>" + "<".repeat(100_000),
                "<" + "a".repeat(100_000), "<a:".repeat(50_000)})
            assertTimeoutPreemptively(Duration.ofSeconds(2), () -> Redact.text(input));
    }

    // Aether prints group:artifact:extension:version; a credential word in the artifact id must not hide the version.
    @Test void typedMavenCoordinatesWithCredentialWordsStayReadable() {
        for (String message : new String[]{
                "Could not find artifact org.springframework.security:spring-security-oauth2-authorization-server:jar:7.0.1 in central",
                "Failed to read artifact descriptor for org.springframework.security:spring-security-oauth2-authorization-server:pom:7.0.1",
                "com.example:token-store:test-jar:1.2.3-SNAPSHOT"})
            assertEquals(message, Redact.text(message));
        String[][] stillRedacted = {
                {"com.example:token:S3cretValue", "com.example:token=***"},
                {"com.example:token:jar:S3cretValue", "com.example:token=***"},
                {"com.example:token:jar:s3cretValue", "com.example:token=***"},
                {"com.example:token:S3cretValue:1.0", "com.example:token=***"},
                {"com.example:token:s3cretvalue:1.0", "com.example:token=***"},
                {"com.example:token:jar:s3cretvalue:1.0", "com.example:token=***"},
                {"repository.password:jar:1.0", "repository.password=***"},
        };
        for (String[] c : stillRedacted) assertEquals(c[1], Redact.text(c[0]), c[0]);
    }

    private static final class CyclicException extends Exception {
        private Throwable next;

        private CyclicException(String message) { super(message); }

        @Override public synchronized Throwable getCause() { return next; }
    }
}
