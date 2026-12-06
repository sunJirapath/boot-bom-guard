package io.github.bootbomguard.core;

import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class Redact {
    private static final Pattern URL_USERINFO = Pattern.compile("(//)[^/\\s]*@");
    private static final Pattern BARE_USERINFO = Pattern.compile("(^|[\\s=(\\[])[^\\s/:@=(\\[]++:[^\\s/@]*+@");
    private static final Pattern URL = Pattern.compile(
            "(?i)(?<![a-z0-9+.-])(?:(?:[a-z][a-z0-9+.-]*:)?//|\\*{3}@)[^\\s<>\"']+");
    // Start tags may carry attributes; a quoted value may contain '>' or "/>", and a lone quote is treated as text.
    // The value runs to the element's own closing tag (or the end), over CDATA, comments, processing instructions
    // and child elements. A nested element of the same name ends the value early (regular expressions cannot count).
    // A namespace prefix (<cfg:password>) is part of the name, so the closing tag must carry the same prefix.
    private static final Pattern XML_SECRET = Pattern.compile(
            "(?is)(<((?:[\\w.-]++:)?(?:password|passwd|token|secret|authorization|api[-_]?key)[\\w-]*+)"
                    + "(?:\\s(?:[^<>\"']++|\"[^\"<]*+\"|'[^'<]*+'|[\"'])*+)?(?<!/)>)"
                    + "(?:<!\\[CDATA\\[(?:[^\\]]++|\\](?!\\]>))*+(?:\\]\\]>|\\z)|<!--(?:[^-]++|-(?!->))*+(?:-->|\\z)"
                    + "|<\\?(?:[^?]++|\\?(?!>))*+(?:\\?>|\\z)|[^<]++|<(?!/\\2[\\s>]))*+");
    // Unterminated quoted values consume the rest of the message rather than expose a secret suffix.
    // Each separator alternative owns its whitespace run possessively: a shared greedy run would be rescanned by
    // every alternative after each backtracking step (quadratic time for a credential word followed by spaces).
    private static final Pattern SECRET = Pattern.compile(
            "(?is)(?<![\\w-])((?=[\\w-]*(?:password|passwd|token|secret|authorization|bearer|api[-_]?key))[\\w-]++)[\"']?"
                    + "(?:\\s*+[=:]\\s*+|\\s++(?=(?:basic|bearer)\\s)|(?<=basic|bearer)\\s++)"
                    + "(?:(?:basic|bearer)\\s++)?(?:\"(?:\\\\.|[^\"\\\\])*+(?:\"|\\\\?\\z)"
                    + "|'(?:\\\\.|[^'\\\\])*+(?:'|\\\\?\\z)|\\S+)");
    // A dotted group id makes group:artifact[:version] or group:artifact version a coordinate, not a key/value pair.
    // Resolver's group:artifact:extension:version form is only recognized for a known packaging extension and a
    // version starting with a digit; any other four-part form (including a classifier) stays a key/value candidate.
    // Groups: 1 = group id, 2 = typed version, 3 = colon version, 4 = space-separated version.
    private static final Pattern COORDINATE = Pattern.compile(
            "(?<![\\w.-])([\\w-]+(?:\\.[\\w-]+)+):[\\w.-]+(?::(?:jar|pom|war|ear|rar|zip|aar|test-jar|maven-plugin"
                    + "|ejb|ejb-client|java-source|javadoc|bundle|module):([0-9][\\w.-]*+)(?![\\w.:-])"
                    + "|:([\\w.-]+)|\\s+([\\w.-]+))?");
    // A credential word standing alone in a key: preceded by the key start, '-', '_', a digit or a camelCase change,
    // including one after an acronym (DBPassword, APIToken) and an all-caps word ending the key (DBPASSWORD).
    // Digits followed by lowercase letters make a different name (password4j); trailing digits alone do not (password2).
    private static final Pattern SECRET_WORD = Pattern.compile(
            "(?:^|(?<=[-_0-9])|(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])"
                    + "|(?<=[A-Z])(?=(?:PASSWORD|PASSWD|TOKEN|SECRET|AUTHORIZATION|BEARER|API[-_]?KEY)S?(?![A-Za-z])))"
                    + "(?i:password|passwd|token|secret|authorization|bearer|api[-_]?key)(?i:s)?"
                    + "(?![a-z])(?![0-9]++[a-z])");
    private static final Pattern WHITESPACE = Pattern.compile("(?U)\\s+");

    private Redact() {}

    public static String text(String value) {
        value = URL_USERINFO.matcher(value).replaceAll("$1***@");
        value = BARE_USERINFO.matcher(value).replaceAll("$1***@");
        // Encoded query keys and opaque fragments can carry secrets without a recognizable key name.
        value = URL.matcher(value).replaceAll(match -> {
            String url = match.group();
            int query = url.indexOf('?'), fragment = url.indexOf('#');
            int suffix = query < 0 ? fragment : fragment < 0 ? query : Math.min(query, fragment);
            return Matcher.quoteReplacement(suffix < 0 ? url : url.substring(0, suffix + 1) + "***");
        });
        value = XML_SECRET.matcher(value).replaceAll("$1***");
        Matcher secrets = SECRET.matcher(value);
        Matcher coordinates = COORDINATE.matcher(value);
        StringBuilder redacted = new StringBuilder(value.length());
        int copied = 0;
        int coordinateEnd = -1;
        boolean moreCoordinates = true;
        while (secrets.find()) {
            // A failed find() restarts from the beginning on the next call, so stop scanning once exhausted.
            while (moreCoordinates && coordinateEnd < secrets.start()) {
                moreCoordinates = coordinates.find();
                if (moreCoordinates) coordinateEnd = coordinates.end();
            }
            // coordinateEnd only reaches secrets.end() while the coordinate matcher holds a successful match.
            if (coordinateEnd >= secrets.end() && coordinates.start() <= secrets.start()
                    && readableCoordinate(secrets, coordinates)) continue;
            redacted.append(value, copied, secrets.start()).append(secrets.group(1)).append("=***");
            copied = secrets.end();
        }
        return redacted.append(value, copied, value.length()).toString();
    }

    // A key inside the group id must not itself name a credential (repository.password:value); a key in the
    // artifact position is only kept when its value is a version (group:token:1.0), not an arbitrary word.
    private static boolean readableCoordinate(Matcher secret, Matcher coordinate) {
        if (secret.start() < coordinate.end(1)) return !SECRET_WORD.matcher(secret.group(1)).find();
        String version = coordinate.group(2) != null ? coordinate.group(2)
                : coordinate.group(3) != null ? coordinate.group(3) : coordinate.group(4);
        return version != null && version.charAt(0) >= '0' && version.charAt(0) <= '9';
    }

    public static String cause(Throwable t) {
        if (t == null) return "unknown";
        try {
            Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
            StringBuilder result = new StringBuilder();
            for (int links = 0; t != null && links < 5 && seen.add(t); links++) {
                if (!result.isEmpty()) result.append(" <- caused by ");
                result.append(t.getClass().getSimpleName());
                String message = t.getMessage();
                if (message != null && !message.isBlank()) {
                    message = text(message);
                    message = WHITESPACE.matcher(message).replaceAll(" ").trim();
                    if (message.length() > 300) message = message.substring(0, 300) + "...";
                    result.append(": ").append(message);
                }
                if (links < 4) t = t.getCause();
            }
            return Guard.safe(result.toString());
        } catch (Throwable ignored) {
            return "unknown";
        }
    }
}
