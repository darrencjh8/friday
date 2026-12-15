package name.abuchen.portfolio.cli;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.BindException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpServer;

/**
 * OAuth login, headless, for the PP built-in quote feed.
 *
 * PP desktop authenticates via Eclipse secure storage (Equinox), which does
 * not exist in this plain-JAR CLI, so PortfolioPerformanceFeed can never log
 * in here. This class mirrors PP's own wire protocol (same client id,
 * endpoints, PKCE flow, callback ports and token-file format) with plain
 * JDK HTTP: the user logs in once in a browser (pp-oauth-login), the
 * refresh token is stored base64 on the first line of the token file
 * (mode 0600), and HeadlessPpFeed refreshes access tokens from it,
 * persisting rotated refresh tokens back to the same file.
 */
public final class PpOauth {
    static final String CLIENT_ID = "d6d0voq1w081sxty0qq7a";
    static final String accountsBaseUrl = "https://accounts.portfolio-performance.info/oidc";
    static final String API_RESOURCE = "https://api.portfolio-performance.info";
    static final String authScope = "openid offline_access";
    static final int[] CALLBACK_PORTS = { 49968, 55968, 59968 };
    static final String TOKEN_ENV = "PP_TOKEN_FILE";

    private static final SecureRandom secureRandom = new SecureRandom();

    private PpOauth() {
    }

    record Pkce(
            String verifier, String challenge) {
    }

    record TokenResponse(
            String accessToken, String refreshToken, String idToken, long expiresIn) {
    }

    static final class TokenHttpException extends IOException {
        private static final long serialVersionUID = 1L;
        final int status;

        TokenHttpException(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    // --- token file -------------------------------------------------------

    static Path tokenFile() {
        String env = System.getenv(TOKEN_ENV);
        if (env != null && !env.isBlank()) {
            return Paths.get(env);
        }
        return Paths.get(System.getProperty("user.home"), ".portfolio-performance", "token_storage");
    }

    static Optional<String> readRefreshToken(Path file) {
        try {
            if (!Files.exists(file)) {
                return Optional.empty();
            }
            List<String> lines = Files.readAllLines(file, StandardCharsets.UTF_8);
            if (lines.isEmpty() || lines.get(0).isBlank()) {
                return Optional.empty();
            }
            String first = lines.get(0).trim();
            try {
                return Optional.of(new String(
                    Base64.getDecoder().decode(first), StandardCharsets.UTF_8));
            } catch (IllegalArgumentException notBase64) {
                return Optional.of(first);
            }
        } catch (IOException e) {
            return Optional.empty();
        }
    }

    static void writeRefreshToken(Path file, String token) throws IOException {
        Path parent = file.toAbsolutePath().getParent();
        if (parent != null) {
            Files.createDirectories(parent);
        }
        String line = Base64.getEncoder().encodeToString(token.getBytes(StandardCharsets.UTF_8)) + "\n";
        Files.write(file, line.getBytes(StandardCharsets.UTF_8));
        try {
            Files.setPosixFilePermissions(file, PosixFilePermissions.fromString("rw-------"));
        } catch (IOException | UnsupportedOperationException | SecurityException ignore) {
            // ignore unsupported OS or file system
        }
    }

    static void deleteTokenFile(Path file) {
        try {
            Files.deleteIfExists(file);
        } catch (IOException ignore) {
            // best effort
        }
    }

    // --- PKCE / auth URL --------------------------------------------------

    static byte[] sha256(String value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static String base64Url(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    static Pkce pkce() {
        byte[] random = new byte[48];
        secureRandom.nextBytes(random);
        String verifier = base64Url(random);
        return new Pkce(verifier, base64Url(sha256(verifier)));
    }

    static String buildAuthUrl(String redirectUri, String state, Pkce pkce, String accountsBase) {
        return accountsBase + "/auth"
                + "?response_type=code"
                + "&prompt=" + URLEncoder.encode("login consent", StandardCharsets.UTF_8)
                + "&code_challenge=" + pkce.challenge()
                + "&code_challenge_method=S256"
                + "&client_id=" + CLIENT_ID
                + "&redirect_uri=" + URLEncoder.encode(redirectUri, StandardCharsets.UTF_8)
                + "&scope=" + URLEncoder.encode(authScope, StandardCharsets.UTF_8)
                + "&state=" + state;
    }

    // --- token endpoint -----------------------------------------------------

    static TokenResponse exchangeCode(HttpClient http, String tokenEndpoint, String code,
            String verifier, String redirectUri) throws IOException,
            InterruptedException {
        Map<String,
                String> params = new LinkedHashMap<>();
        params.put("client_id", CLIENT_ID);
        params.put("code", code);
        params.put("code_verifier", verifier);
        params.put("redirect_uri", redirectUri);
        params.put("grant_type", "authorization_code");
        return postToken(http, tokenEndpoint, params);
    }

    static TokenResponse refresh(HttpClient http, String tokenEndpoint, String refreshToken,
            String resource) throws IOException,
            InterruptedException {
        Map<String,
                String> params = new LinkedHashMap<>();
        params.put("grant_type", "refresh_token");
        params.put("client_id", CLIENT_ID);
        params.put("refresh_token", refreshToken);
        if (resource != null) {
            params.put("resource", resource);
        }
        return postToken(http, tokenEndpoint, params);
    }

    private static TokenResponse postToken(HttpClient http, String tokenEndpoint,
            Map<String,
                    String> params) throws IOException,
            InterruptedException {
        StringBuilder payload = new StringBuilder();
        for (Map.Entry<String,
                String> entry : params.entrySet()) {
            if (payload.length() > 0) {
                payload.append("&");
            }
            payload.append(entry.getKey()).append("=")
                    .append(URLEncoder.encode(entry.getValue(), StandardCharsets.UTF_8));
        }
        HttpRequest request = HttpRequest.newBuilder(URI.create(tokenEndpoint))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .POST(
                        HttpRequest.BodyPublishers.ofString(payload.toString(), StandardCharsets.UTF_8))
                .build();
        HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() != 200) {
            String body = response.body() == null ? "" : response.body();
            if (body.length() > 200) {
                body = body.substring(0, 200);
            }
            throw new TokenHttpException(response.statusCode(),
                    "token endpoint HTTP " + response.statusCode() + ": " + body);
        }
        JsonObject json = JsonParser.parseString(response.body()).getAsJsonObject();
        return new TokenResponse(
                json.has("access_token") ? json.get("access_token").getAsString() : null,
                json.has("refresh_token") ? json.get("refresh_token").getAsString() : null,
                json.has("id_token") ? json.get("id_token").getAsString() : null,
                json.has("expires_in") ? json.get("expires_in").getAsLong() : 0);
    }

    // --- query helpers --------------------------------------------------------

    static Map<String,
            String> parseQuery(String query) {
        Map<String,
                String> result = new LinkedHashMap<>();
        if (query == null || query.isEmpty()) {
            return result;
        }
        for (String pair : query.split("&")) {
            int eq = pair.indexOf('=');
            if (eq < 0) {
                result.put(URLDecoder.decode(pair, StandardCharsets.UTF_8), "");
            } else {
                result.put(URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8),
                        URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8));
            }
        }
        return result;
    }

    static Optional<String> extractCode(String input) {
        if (input == null) {
            return Optional.empty();
        }
        String value = input.trim();
        if (value.isEmpty()) {
            return Optional.empty();
        }
        int q = value.indexOf('?');
        if (q >= 0) {
            String code = parseQuery(value.substring(q + 1)).get("code");
            return code == null || code.isEmpty() ? Optional.empty() : Optional.of(code);
        }
        return value.chars().anyMatch(Character::isWhitespace) ? Optional.empty() : Optional.of(value);
    }

    static JsonObject jwtClaims(String jwt) {
        if (jwt == null) {
            return null;
        }
        String[] parts = jwt.split("\\.");
        if (parts.length < 2) {
            return null;
        }
        try {
            byte[] payload = Base64.getUrlDecoder().decode(parts[1]);
            return JsonParser.parseString(new String(payload, StandardCharsets.UTF_8)).getAsJsonObject();
        } catch (Exception e) {
            return null;
        }
    }

    // --- interactive login ----------------------------------------------------


    static Map<String,
            Object> login(Map<String,
            String> params) throws Exception {
        Path file = params.containsKey("token-file")
                ? Paths.get(params.get("token-file")) : tokenFile();
        String accountsBase = params.getOrDefault("accounts-base", accountsBaseUrl);
        long timeoutSeconds = Long.parseLong(params.getOrDefault("timeout-seconds", "300"));

        CompletableFuture<String[]> callback = new CompletableFuture<>();
        HttpServer server = null;
        int port = -1;
        List<Integer> tried = new ArrayList<>();
        for (int candidate : CALLBACK_PORTS) {
            tried.add(candidate);
            try {
                server = HttpServer.create(new InetSocketAddress("localhost", candidate), 0);
                port = candidate;
                break;
            } catch (BindException busy) {
                // try next port, same as PP desktop
            }
        }
        if (server == null) {
            throw new IOException("could not bind localhost callback ports " + tried
                    + " (another PP login running?)");
        }
        server.createContext("/success", exchange -> {
            String query = exchange.getRequestURI().getRawQuery();
            byte[] resp = "Login received, you can close this window.".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "text/plain; charset=UTF-8");
            exchange.sendResponseHeaders(200, resp.length);
            try (OutputStream os = exchange.getResponseBody()) {
                os.write(resp);
            }
            Map<String,
                    String> q = parseQuery(query);
            callback.complete(new String[] { q.get("code"), q.get("state"), q.get("error") });
        });
        server.start();
        try {
            // Manual fallback: user pastes the redirect URL (or bare code) on stdin.
            // Needed when the browser cannot reach this machine's localhost.
            Thread stdin = new Thread(() -> {
                try {
                    String line = new BufferedReader(new InputStreamReader(
                                System.in, StandardCharsets.UTF_8))
                            .readLine();
                    if (line != null && !line.isBlank()) {
                        Map<String,
                                String> q = line.contains("?") ? parseQuery(line.substring(line.indexOf('?') + 1))
                                : Map.of("code", line.trim());
                        callback.complete(new String[] { q.get("code"), q.get("state"), q.get("error") });
                    }
                } catch (IOException ignore) {
                    // stdin closed: callback server path still works
                }
            });
            stdin.setDaemon(true);
            stdin.start();

            Pkce pkce = pkce();
            String state = UUID.randomUUID().toString();
            String redirectUri = "http://localhost:" + port + "/success";
            String url = buildAuthUrl(redirectUri, state, pkce, accountsBase);
            System.err.println("PP_OAUTH_URL " + url);
            System.err.println("PP_OAUTH open the URL above, log in to Portfolio Performance,"
                    + " then either wait for the redirect or paste the redirect URL/code here.");

            String[] result;
            if (params.containsKey("code")) {
                // Code supplied up front (still same process as the printed
                // auth URL, so the PKCE verifier matches).
                result = new String[] { extractCode(params.get("code")).orElse(null), null, null };
            } else {
                try {
                    result = callback.get(timeoutSeconds, TimeUnit.SECONDS);
                } catch (TimeoutException e) {
                throw new IOException("timed out after " + timeoutSeconds
                        + "s waiting for OAuth callback (login again to get a fresh URL)");
                }
            }
            String code = result[0];
            String returnedState = result[1];
            String error = result[2];
            if (error != null && !error.isEmpty()) {
                throw new IOException("oauth error from provider: " + error);
            }
            if (returnedState != null && !returnedState.equals(state)) {
                throw new IOException("oauth state mismatch, aborting");
            }
            if (code == null || code.isEmpty()) {
                throw new IOException("no authorization code received");
            }

            TokenResponse tokens = exchangeCode(HttpClient.newHttpClient(),
                    accountsBase + "/token", code, pkce.verifier(), redirectUri);
            if (tokens.refreshToken() == null || tokens.refreshToken().isEmpty()) {
                throw new IOException("token response contained no refresh token (offline_access scope missing?)");
            }
            writeRefreshToken(file, tokens.refreshToken());

            Map<String,
                    Object> response = new LinkedHashMap<>();
            response.put("status", "ok");
            response.put("token_file", file.toString());
            return response;
        } finally {
            server.stop(0);
        }
    }
}
