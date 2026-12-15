package name.abuchen.portfolio.cli;

import static org.junit.Assert.*;

import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import com.sun.net.httpserver.HttpServer;

public class PpOauthTest {
    @Rule
    public TemporaryFolder tmp = new TemporaryFolder();

    @Test
    public void tokenFileRoundtripAndForced600() throws Exception {
        Path f = tmp.newFolder().toPath().resolve("sub/token_storage");
        PpOauth.writeRefreshToken(f, "refresh-abc-123");
        assertEquals("refresh-abc-123", PpOauth.readRefreshToken(f).orElse(null));
        if (f.getFileSystem().supportedFileAttributeViews().contains("posix")) {
            assertEquals(PosixFilePermissions.fromString("rw-------"),
                    Files.getPosixFilePermissions(f));
        }
        PpOauth.deleteTokenFile(f);
        assertFalse(Files.exists(f));
        assertFalse(PpOauth.readRefreshToken(f).isPresent());
    }

    @Test
    public void pkceChallengeMatchesVerifier() throws Exception {
        PpOauth.Pkce pkce = PpOauth.pkce();
        assertTrue(pkce.verifier().length() >= 43);
        byte[] digest = PpOauth.sha256(pkce.verifier());
        String expected = PpOauth.base64Url(digest);
        assertEquals(expected, pkce.challenge());
        assertFalse(pkce.challenge().contains("="));
    }

    @Test
    public void authUrlCarriesPkceStateAndRedirect() {
        PpOauth.Pkce pkce = new PpOauth.Pkce("verifierX", "challengeY");
        String url = PpOauth.buildAuthUrl("http://localhost:49968/success", "state-1", pkce,
                "https://accounts.example/oidc");
        assertTrue(url.startsWith("https://accounts.example/oidc/auth?response_type=code"));
        assertTrue(url.contains("code_challenge=challengeY"));
        assertTrue(url.contains("code_challenge_method=S256"));
        assertTrue(url.contains("client_id=" + PpOauth.CLIENT_ID));
        assertTrue(url.contains("state=state-1"));
        assertTrue(url.contains("scope=openid+offline_access"));
        assertTrue(url.contains("redirect_uri=http%3A%2F%2Flocalhost%3A49968%2Fsuccess"));
        assertTrue(url.contains("prompt=login+consent"));
    }

    @Test
    public void extractCodeFromUrlAndBareCode() {
        assertEquals("abc123", PpOauth.extractCode("http://localhost:49968/success?code=abc123&state=s").get());
        assertEquals("barecode", PpOauth.extractCode("barecode").get());
        assertFalse(PpOauth.extractCode("http://localhost/success?error=access_denied").isPresent());
    }

    @Test
    public void exchangeCodePostsFormAndParsesTokens() throws Exception {
        AtomicReference<String> bodySeen = new AtomicReference<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("localhost", 0), 0);
        server.createContext("/token", ex -> {
            bodySeen.set(new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            byte[] resp = ("{\"access_token\":\"at-1\",\"refresh_token\":\"rt-1\","
                    + "\"id_token\":\"id-1\",\"expires_in\":3600}").getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().set("Content-Type", "application/json");
            ex.sendResponseHeaders(200, resp.length);
            try (OutputStream os = ex.getResponseBody()) {
                os.write(resp);
            }
        });
        server.start();
        try {
            String endpoint = "http://localhost:" + server.getAddress().getPort() + "/token";
            PpOauth.TokenResponse r = PpOauth.exchangeCode(HttpClient.newHttpClient(), endpoint,
                    "code-9", "verifier-9", "http://localhost:49968/success");
            assertEquals("at-1", r.accessToken());
            assertEquals("rt-1", r.refreshToken());
            assertEquals("id-1", r.idToken());
            String body = bodySeen.get();
            assertTrue(body.contains("grant_type=authorization_code"));
            assertTrue(body.contains("code=code-9"));
            assertTrue(body.contains("code_verifier=verifier-9"));
            assertTrue(body.contains("client_id=" + PpOauth.CLIENT_ID));
            assertTrue(body.contains("redirect_uri=http%3A%2F%2Flocalhost%3A49968%2Fsuccess"));
        } finally {
            server.stop(0);
        }
    }

    @Test
    public void queryParseDecodes() {
        Map<String,
                String> q = PpOauth.parseQuery("code=a%20b&state=x%2By");
        assertEquals("a b", q.get("code"));
        assertEquals("x+y", q.get("state"));
    }
}
