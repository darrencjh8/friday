package name.abuchen.portfolio.cli;

import static org.junit.Assert.*;

import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.After;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import com.sun.net.httpserver.HttpServer;

import name.abuchen.portfolio.model.LatestSecurityPrice;
import name.abuchen.portfolio.model.Security;
import name.abuchen.portfolio.model.SecurityPrice;
import name.abuchen.portfolio.online.AuthenticationExpiredException;
import name.abuchen.portfolio.online.FeedConfigurationException;
import name.abuchen.portfolio.online.QuoteFeed;
import name.abuchen.portfolio.online.QuoteFeedData;
import name.abuchen.portfolio.online.RateLimitExceededException;

/**
 * headless feed against a local stub of the PP accounts/API servers:
 * refresh-token rotation, candle/quote parsing, auth gating, error mapping.
 */
public class HeadlessPpFeedTest {
    @Rule
    public TemporaryFolder tmp = new TemporaryFolder();

    private HttpServer server;
    private String base;
    private Path tokenFile;
    private final AtomicReference<String> tokenBody = new AtomicReference<>("");
    private final AtomicReference<String> authHeader = new AtomicReference<>("");
    private final AtomicReference<String> candleQuery = new AtomicReference<>("");
    volatile int tokenStatus = 200;
    volatile int candleStatus = 200;
    volatile String plan = "premium";

    static String jwt(String plan, long expEpochSec) {
        Base64.Encoder enc = Base64.getUrlEncoder().withoutPadding();
        String header = enc.encodeToString("{\"alg\":\"none\"}".getBytes(StandardCharsets.UTF_8));
        String payload = enc.encodeToString(
                ("{\"exp\":" + expEpochSec + ",\"plan\":\"" + plan + "\"}").getBytes(StandardCharsets.UTF_8));
        return header + "." + payload + ".sig";
    }

    private void respond(com.sun.net.httpserver.HttpExchange ex, int status, String body) throws java.io.IOException {
        byte[] resp = body.getBytes(StandardCharsets.UTF_8);
        ex.sendResponseHeaders(status, resp.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(resp);
        }
    }

    @Before
    public void setUp() throws Exception {
        tokenFile = tmp.newFolder().toPath().resolve("token_storage");
        server = HttpServer.create(new InetSocketAddress("localhost", 0), 0);
        server.createContext("/token", ex -> {
            tokenBody.set(new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            if (tokenStatus != 200) {
                respond(ex, tokenStatus, "{\"error\":\"invalid_grant\"}");
                return;
            }
            long exp = Instant.now().getEpochSecond() + 3600;
            String json = "{\"access_token\":\"" + jwt(plan, exp)
                    + "\",\"refresh_token\":\"rt-new\",\"expires_in\":3600}";
            respond(ex, 200, json);
        });
        server.createContext("/v1/candle", ex -> {
            authHeader.set(ex.getRequestHeaders().getFirst("Authorization"));
            candleQuery.set(ex.getRequestURI().getRawQuery());
            if (candleStatus != 200) {
                respond(ex, candleStatus, "{}");
                return;
            }
            long t1 = LocalDate.of(2026, 12, 14).atStartOfDay(ZoneOffset.UTC).toEpochSecond();
            long t2 = LocalDate.of(2026, 12, 15).atStartOfDay(ZoneOffset.UTC).toEpochSecond();
            respond(ex, 200, "{\"s\":\"ok\",\"t\":[" + t1 + "," + t2 + "],"
                    + "\"c\":[100.5,101.25],\"h\":[102,103],\"l\":[99,100]}");
        });
        server.createContext("/sample/v1/candle", ex -> {
            candleQuery.set(ex.getRequestURI().getRawQuery());
            long t1 = LocalDate.of(2026, 12, 15).atStartOfDay(ZoneOffset.UTC).toEpochSecond();
            respond(ex, 200, "{\"s\":\"ok\",\"t\":[" + t1 + "],\"c\":[55.5],\"h\":[56],\"l\":[54]}");
        });
        server.createContext("/v1/quote/us", ex -> {
            authHeader.set(ex.getRequestHeaders().getFirst("Authorization"));
            long t = LocalDate.of(2026, 12, 15).atStartOfDay(ZoneOffset.UTC).toEpochSecond();
            respond(ex, 200, "{\"t\":" + t + ",\"c\":101.25,\"h\":103,\"l\":100}");
        });
        server.start();
        base = "http://localhost:" + server.getAddress().getPort();
    }

    @After
    public void tearDown() {
        server.stop(0);
    }

    private HeadlessPpFeed feed() {
        return new HeadlessPpFeed(tokenFile, base, base, HttpClient.newHttpClient());
    }

    private static Security security(String ticker) {
        Security sec = new Security();
        sec.setName(ticker + " Corp");
        sec.setTickerSymbol(ticker);
        sec.setFeed(HeadlessPpFeed.feedId);
        return sec;
    }

    @Test
    public void historicalRefreshesRotatesPersistsAndParses() throws Exception {
        PpOauth.writeRefreshToken(tokenFile, "rt-old");
        Security sec = security("AAPL");
        sec.addPrice(new SecurityPrice(
                LocalDate.of(2026, 12, 11), 100_00000000L));

        QuoteFeedData data = feed().getHistoricalQuotes(sec, false);
        assertTrue(data.getErrors().toString(), data.getErrors().isEmpty());
        assertEquals(2, data.getPrices().size());
        assertEquals(10125_000000L, data.getPrices().get(1).getValue());
        assertEquals(LocalDate.of(2026, 12, 15), data.getPrices().get(1).getDate());

        // refresh grant used rt-old + api resource; rotated token persisted
        assertTrue(tokenBody.get().contains("grant_type=refresh_token"));
        assertTrue(tokenBody.get().contains("refresh_token=rt-old"));
        assertTrue(tokenBody.get().contains("resource="));
        assertEquals("rt-new", PpOauth.readRefreshToken(tokenFile).orElse(null));
        assertTrue(authHeader.get() != null && authHeader.get().startsWith("Bearer "));
        assertTrue(candleQuery.get().contains("symbol=AAPL"));
        assertTrue(candleQuery.get().contains("from="));
    }

    @Test
    public void noTokenFileThrowsAuthenticationExpired() throws Exception {
        try {
            feed().getHistoricalQuotes(security("AAPL"), false);
            fail("expected AuthenticationExpiredException");
        } catch (AuthenticationExpiredException expected) {
            assertTrue(expected.getMessage().contains("pp-oauth-login"));
        }
    }

    @Test
    public void refresh400ClearsTokenFileAndThrows() throws Exception {
        PpOauth.writeRefreshToken(tokenFile, "rt-dead");
        tokenStatus = 400;
        try {
            feed().getHistoricalQuotes(security("AAPL"), false);
            fail("expected AuthenticationExpiredException");
        } catch (AuthenticationExpiredException expected) {
            // ok
        }
        assertFalse(PpOauth.readRefreshToken(tokenFile).isPresent());
    }

    @Test
    public void sampleSymbolWorksWithoutToken() throws Exception {
        QuoteFeedData data = feed().getHistoricalQuotes(security("AMZN"), false);
        assertTrue(data.getErrors().toString(), data.getErrors().isEmpty());
        assertEquals(1, data.getPrices().size());
        assertEquals(5550_000000L, data.getPrices().get(0).getValue());
    }

    @Test
    public void latestQuoteRequiresPremiumPlan() throws Exception {
        PpOauth.writeRefreshToken(tokenFile, "rt-old");
        Optional<LatestSecurityPrice> latest = feed().getLatestQuote(security("AAPL"));
        assertTrue(latest.isPresent());
        assertEquals(10125_000000L, latest.get().getValue());
        assertEquals(LocalDate.of(2026, 12, 15), latest.get().getDate());
    }

    @Test
    public void latestQuoteEmptyForNonPremiumAndEU() throws Exception {
        PpOauth.writeRefreshToken(tokenFile, "rt-old");
        plan = "free";
        assertFalse(feed().getLatestQuote(security("AAPL")).isPresent());

        plan = "premium";
        assertFalse(feed().getLatestQuote(security("MBG.DE")).isPresent());
    }

    @Test
    public void http429And403MapToFeedExceptions() throws Exception {
        PpOauth.writeRefreshToken(tokenFile, "rt-old");
        candleStatus = 429;
        try {
            feed().getHistoricalQuotes(security("AAPL"), false);
            fail("expected RateLimitExceededException");
        } catch (RateLimitExceededException expected) {
            // ok
        }
        candleStatus = 403;
        try {
            feed().getHistoricalQuotes(security("MSFT"), false);
            fail("expected FeedConfigurationException");
        } catch (FeedConfigurationException expected) {
            // ok
        }
    }

    @Test
    public void nullTickerReturnsErrorData() throws Exception {
        QuoteFeedData data = feed().getHistoricalQuotes(new Security(), false);
        assertFalse(data.getErrors().isEmpty());
    }

    @Test
    public void clientResolverReturnsHeadlessFeedForPP() {
        QuoteFeed f = PpClient.quoteFeedProvider("PP");
        assertTrue(f instanceof HeadlessPpFeed);
        assertEquals("PP", f.getId());
    }
}
