package name.abuchen.portfolio.cli;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.DayOfWeek;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.TemporalAdjusters;
import java.util.Optional;
import java.util.Set;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import name.abuchen.portfolio.model.LatestSecurityPrice;
import name.abuchen.portfolio.model.Security;
import name.abuchen.portfolio.model.SecurityPrice;
import name.abuchen.portfolio.money.Values;
import name.abuchen.portfolio.online.AuthenticationExpiredException;
import name.abuchen.portfolio.online.FeedConfigurationException;
import name.abuchen.portfolio.online.QuoteFeed;
import name.abuchen.portfolio.online.QuoteFeedData;
import name.abuchen.portfolio.online.QuoteFeedException;
import name.abuchen.portfolio.online.RateLimitExceededException;

/**
 * Headless twin of the desktop provider (feed id "PP").
 *
 * The desktop provider can never authenticate in this plain-JAR CLI: its
 * OAuth client relies on Eclipse secure storage, which needs the OSGi
 * runtime. This provider mirrors the same wire protocol (endpoints, sample
 * symbols, EU latest-quote skip, premium-plan gate, error mapping) but
 * stores the refresh token in a plain 0600 file (see PpOauth) and creates
 * its own HTTP client. Token refresh rotation is persisted immediately,
 * mirroring upstream OAuthClient.
 */
public class HeadlessPpFeed
        implements QuoteFeed {
    static final String feedId = "PP";
    static final String apiBaseUrl = "https://api.portfolio-performance.info";

    private static final Set<String> SAMPLE_SYMBOLS = Set.of(
            "AMZN",
            "NVD.F",
            "MBG.DE",
            "DTG.DE",
            "IQQY.DE",
            "SXRS.DE",
            "EUNH.DE",
            "IQQN.DE",
            "X014.DE",
            "IQQE.DE");

    private static final Set<String> EU_EXCHANGES = Set.of(
            "AS", "AT", "BD", "BE", "BR", "CO", "DE", "DU", "F", "HA", "HE", "HM", "IR", "IS", "L", "LS", "MC",
            "ME", "MI", "MU", "OL", "PA", "PR", "RG", "SC", "ST", "SW", "SX", "TG", "TL", "VI", "VS", "WA");

    private final Path tokenFile;
    private final String accountsBase;
    private final String apiBase;
    private final HttpClient http;

    private volatile String cachedAccessToken;
    private volatile long cachedAccessTokenExpiresAt;

    HeadlessPpFeed(
            Path tokenFile, String accountsBase, String apiBase, HttpClient http) {
        this.tokenFile = tokenFile;
        this.accountsBase = accountsBase;
        this.apiBase = apiBase;
        this.http = http;
    }

    @Override
    public String getId() {
        return feedId;
    }

    @Override
    public String getName() {
        return "Portfolio Performance (built-in)";
    }

    @Override
    public QuoteFeedData getHistoricalQuotes(Security security, boolean includeBoundary)
            throws QuoteFeedException {
        String ticker = security.getTickerSymbol();
        if (ticker == null || ticker.isEmpty()) {
            return QuoteFeedData.withError(
                    new IOException("missing ticker symbol for security " + security.getName()));
        }
        boolean sample = SAMPLE_SYMBOLS.contains(ticker);
        String token = sample ? null : requireAccessToken();

        LocalDate start;
        if (!security.getPrices().isEmpty()) {
            LocalDate last = security.getPrices().get(security.getPrices().size() - 1).getDate();
            start = last;
            if (start.getDayOfWeek() != DayOfWeek.MONDAY) {
                start = start.with(TemporalAdjusters.previous(DayOfWeek.MONDAY));
            }
        } else {
            start = LocalDate.now().minusYears(10).withDayOfYear(1);
        }
        long to = LocalDate.now().atStartOfDay(ZoneOffset.UTC).toEpochSecond();
        String url = apiBase + (sample ? "/sample/v1/candle" : "/v1/candle")
                + "?symbol=" + URLEncoder.encode(ticker, StandardCharsets.UTF_8)
                + "&from=" + start.atStartOfDay(ZoneOffset.UTC).toEpochSecond()
                + "&to=" + to;
        JsonObject json = getJson(url, token);
        QuoteFeedData data = new QuoteFeedData();
        if (json == null) {
            return data;
        }
        parseCandle(json, data);
        return data;
    }

    @Override
    public Optional<LatestSecurityPrice> getLatestQuote(Security security) throws QuoteFeedException {
        String ticker = security.getTickerSymbol();
        if (ticker == null || ticker.isEmpty() || isEUEquity(ticker)) {
            return Optional.empty();
        }
        boolean sample = SAMPLE_SYMBOLS.contains(ticker);
        String token = null;
        if (!sample) {
            token = requireAccessToken();
            JsonObject claims = PpOauth.jwtClaims(token);
            if (claims == null || !claims.has("plan") || !"premium".equals(claims.get("plan").getAsString())) {
                return Optional.empty();
            }
        }
        String url = apiBase + (sample ? "/sample/v1/quote/us" : "/v1/quote/us")
                + "?symbol=" + URLEncoder.encode(ticker, StandardCharsets.UTF_8);
        JsonObject json;
        try {
            json = getJson(url, token);
        } catch (QuoteFeedException e) {
            // upstream latest-quote swallows every non-429/403/404 failure
            if (e instanceof RateLimitExceededException || e instanceof FeedConfigurationException) {
                throw e;
            }
            return Optional.empty();
        }
        if (json == null || !json.has("t") || !json.has("c")) {
            return Optional.empty();
        }
        LatestSecurityPrice price = price(json.get("t").getAsLong(),
                number(json.get("c")), number(json.get("h")), number(json.get("l")));
        return price.getValue() > 0 ? Optional.of(price) : Optional.empty();
    }

    private JsonObject getJson(String url, String token) throws QuoteFeedException {
        HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(url))
                .header("Accept", "application/json")
                .timeout(Duration.ofSeconds(60));
        if (token != null) {
            String bearer = "Bearer " + token;
            builder.header("Authorization", bearer);
        }
        HttpResponse<String> response;
        try {
            response = http.send(builder.GET().build(), HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            throw new QuoteFeedException("pp feed request failed: " + e.getMessage()) {
            };
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new QuoteFeedException("pp feed request interrupted") {
            };
        }
        int status = response.statusCode();
        if (status == 429) {
            throw new RateLimitExceededException(
                    Duration.ofMinutes(1),
                    "rate limit exceeded for Portfolio Performance feed");
        }
        if (status == 403 || status == 404) {
            throw new FeedConfigurationException("pp feed HTTP " + status + " for symbol request");
        }
        if (status == 401) {
            throw new AuthenticationExpiredException(
                    "pp feed rejected the access token; run pp-cli pp-oauth-login again");
        }
        if (status != 200) {
            throw new QuoteFeedException("feed HTTP " + status) {
            };
        }
        try {
            return JsonParser.parseString(response.body()).getAsJsonObject();
        } catch (Exception e) {
            throw new QuoteFeedException("pp feed returned unparsable JSON: " + e.getMessage()) {
            };
        }
    }

    private void parseCandle(JsonObject json, QuoteFeedData data) {
        if (json.has("s") && "no_data".equals(json.get("s").getAsString())) {
            return;
        }
        if (!json.has("t") || !json.has("c")) {
            data.addError(new IOException("missing key in candle JSON: "
                    + (!json.has("t") ? "t" : "c")));
            return;
        }
        JsonArray timestamps = json.getAsJsonArray("t");
        JsonArray closes = json.getAsJsonArray("c");
        JsonArray highs = json.has("h") ? json.getAsJsonArray("h") : null;
        JsonArray lows = json.has("l") ? json.getAsJsonArray("l") : null;
        int size = Math.min(timestamps.size(), closes.size());
        for (int i = 0; i < size; i++) {
            LatestSecurityPrice price = price(
                    timestamps.get(i).getAsLong(),
                    number(closes.get(i)),
                    highs != null && i < highs.size() ? number(highs.get(i)) : null,
                    lows != null && i < lows.size() ? number(lows.get(i)) : null);
            if (price.getValue() > 0) {
                data.addPrice(price);
            }
        }
    }

    private static LatestSecurityPrice price(long epochSecond, Double close, Double high, Double low) {
        LatestSecurityPrice price = new LatestSecurityPrice();
        price.setDate(Instant.ofEpochSecond(epochSecond).atZone(ZoneOffset.UTC).toLocalDate());
        price.setValue(close == null ? LatestSecurityPrice.NOT_AVAILABLE : Values.Quote.factorize(close));
        price.setHigh(high == null ? LatestSecurityPrice.NOT_AVAILABLE : Values.Quote.factorize(high));
        price.setLow(low == null ? LatestSecurityPrice.NOT_AVAILABLE : Values.Quote.factorize(low));
        price.setVolume(LatestSecurityPrice.NOT_AVAILABLE);
        return price;
    }

    private static Double number(JsonElement element) {
        return element == null || element.isJsonNull() ? null : element.getAsDouble();
    }

    private String requireAccessToken() throws QuoteFeedException {
        String cached = cachedAccessToken;
        if (cached != null && cachedAccessTokenExpiresAt > Instant.now().getEpochSecond() + 60) {
            return cached;
        }
        Optional<String> refresh = PpOauth.readRefreshToken(tokenFile);
        if (refresh.isEmpty()) {
            throw new AuthenticationExpiredException(
                    "run pp-cli pp-oauth-login once to log in to Portfolio Performance");
        }
        PpOauth.TokenResponse tokens;
        try {
            tokens = PpOauth.refresh(http, accountsBase + "/token", refresh.get(), PpOauth.API_RESOURCE);
        } catch (PpOauth.TokenHttpException e) {
            if (e.status == 400) {
                PpOauth.deleteTokenFile(tokenFile);
                throw new AuthenticationExpiredException(
                        "refresh token rejected (HTTP 400); run pp-cli pp-oauth-login again");
            }
            throw new QuoteFeedException("token refresh failed, status " + e.status) {
            };
        } catch (IOException e) {
            throw new QuoteFeedException("pp token refresh failed: " + e.getMessage()) {
            };
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new QuoteFeedException("pp token refresh interrupted") {
            };
        }
        if (tokens.accessToken() == null || tokens.accessToken().isEmpty()) {
            throw new AuthenticationExpiredException("token response contained no access token");
        }
        if (tokens.refreshToken() != null && !tokens.refreshToken().isEmpty()
                && !tokens.refreshToken().equals(refresh.get())) {
            try {
                PpOauth.writeRefreshToken(tokenFile, tokens.refreshToken());
            } catch (IOException e) {
                throw new QuoteFeedException("could not persist rotated refresh token: " + e.getMessage()) {
                };
            }
        }
        JsonObject claims = PpOauth.jwtClaims(tokens.accessToken());
        long expiresAt = claims != null && claims.has("exp")
                ? claims.get("exp").getAsLong()
                : Instant.now().getEpochSecond() + tokens.expiresIn();
        cachedAccessToken = tokens.accessToken();
        cachedAccessTokenExpiresAt = expiresAt;
        return cachedAccessToken;
    }

    private static boolean isEUEquity(String ticker) {
        int p = ticker.lastIndexOf('.');
        return p >= 0 && EU_EXCHANGES.contains(ticker.substring(p + 1));
    }
}
