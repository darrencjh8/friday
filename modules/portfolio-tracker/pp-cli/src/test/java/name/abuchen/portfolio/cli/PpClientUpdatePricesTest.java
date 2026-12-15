package name.abuchen.portfolio.cli;

import static org.junit.Assert.*;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.ServiceConfigurationError;
import java.util.function.Function;

import org.junit.Test;

import name.abuchen.portfolio.model.Client;
import name.abuchen.portfolio.model.LatestSecurityPrice;
import name.abuchen.portfolio.model.Security;
import name.abuchen.portfolio.model.SecurityPrice;
import name.abuchen.portfolio.model.SecurityProperty;
import name.abuchen.portfolio.online.QuoteFeed;
import name.abuchen.portfolio.online.QuoteFeedData;
import name.abuchen.portfolio.online.QuoteFeedException;
import name.abuchen.portfolio.online.impl.EODHistoricalDataQuoteFeed;

/**
 * Headless price update against an injected feed resolver: no network,
 * no save (save needs the shaded JAR, see pom.xml excludes comment).
 */
public class PpClientUpdatePricesTest {

    static class FakeFeed implements QuoteFeed {
        final String id;
        HistoricalUpdatePolicy policy = HistoricalUpdatePolicy.MERGE;
        List<LatestSecurityPrice> historical = new ArrayList<>();
        Optional<LatestSecurityPrice> latest = Optional.empty();
        boolean fail;
        boolean withDataError;
        String latestTickerSeen;

        FakeFeed(String id) {
            this.id = id;
        }

        @Override
        public String getId() {
            return id;
        }

        @Override
        public String getName() {
            return id;
        }

        @Override
        public QuoteFeedData getHistoricalQuotes(Security security, boolean includeBoundary)
                throws QuoteFeedException {
            if (fail) {
                throw new QuoteFeedException("feed down") {
                };
            }
            QuoteFeedData data = new QuoteFeedData();
            data.addAllPrices(historical);
            if (withDataError) {
                data.addError(new Exception("partial feed error"));
            }
            return data;
        }

        @Override
        public Optional<LatestSecurityPrice> getLatestQuote(Security security)
                throws QuoteFeedException {
            latestTickerSeen = security.getTickerSymbol();
            if (fail) {
                throw new QuoteFeedException("feed down") {
                };
            }
            return latest;
        }

        @Override
        public HistoricalUpdatePolicy getHistoricalUpdatePolicy(Security security) {
            return policy;
        }
    }

    private static Security security(String ticker, String feed) {
        Security sec = new Security();
        sec.setName(ticker + " Corp");
        sec.setTickerSymbol(ticker);
        sec.setFeed(feed);
        return sec;
    }

    private static Map<String, Object> update(Client client, Function<String, QuoteFeed> resolver) {
        return new PpClientUpdatePricesTest().newClient().updatePricesOnClient(client, resolver);
    }

    private PpClient newClient() {
        return new PpClient(new java.io.File("/nonexistent/test.xml"));
    }

    @SuppressWarnings("unchecked")
    private static List<String> errorsOf(Map<String, Object> result) {
        return (List<String>) result.get("errors");
    }

    @Test
    public void manualAndNullFeedsSkippedWithoutChange() {
        FakeFeed manual = new FakeFeed(QuoteFeed.MANUAL);
        Security manualSec = security("MAN", QuoteFeed.MANUAL);
        manualSec.addPrice(new SecurityPrice(LocalDate.of(2024, 1, 2), 100_00000000L));
        Security noFeedSec = security("NON", null);
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(manualSec);
        client.addSecurity(noFeedSec);

        Map<String, Object> result = update(client, id -> manual);

        assertEquals(Boolean.FALSE, result.get("changed"));
        assertEquals(0, result.get("updated_securities"));
        assertEquals(2, result.get("skipped_securities"));
        assertTrue(errorsOf(result).isEmpty());
        assertEquals(1, manualSec.getPrices().size());
    }

    @Test
    public void unknownFeedSkipped() {
        Security sec = security("UNK", "no-such-feed");
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        Map<String, Object> result = update(client, id -> null);

        assertEquals(Boolean.FALSE, result.get("changed"));
        assertEquals(1, result.get("skipped_securities"));
    }

    @Test
    public void historicalAndLatestApplied() {
        LocalDate yesterday = LocalDate.now().minusDays(1);
        FakeFeed feed = new FakeFeed("TEST");
        feed.historical = List.of(new LatestSecurityPrice(yesterday, 123_00000000L));
        feed.latest = Optional.of(new LatestSecurityPrice(LocalDate.now(), 456_00000000L));
        Security sec = security("TST", "TEST");
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        Map<String, Object> result = update(client, id -> feed);

        assertEquals(Boolean.TRUE, result.get("changed"));
        assertEquals(1, result.get("updated_securities"));
        assertTrue(errorsOf(result).isEmpty());
        assertEquals(1, sec.getPrices().size());
        assertEquals(123_00000000L, sec.getPrices().get(0).getValue());
        assertNotNull(sec.getLatest());
        assertEquals(456_00000000L, sec.getLatest().getValue());
    }

    @Test
    public void unchangedPricesReportNoChange() {
        LocalDate yesterday = LocalDate.now().minusDays(1);
        FakeFeed feed = new FakeFeed("TEST");
        feed.historical = List.of(new LatestSecurityPrice(yesterday, 123_00000000L));
        Security sec = security("TST", "TEST");
        sec.addPrice(new SecurityPrice(yesterday, 123_00000000L));
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        Map<String, Object> result = update(client, id -> feed);

        assertEquals(Boolean.FALSE, result.get("changed"));
        assertEquals(0, result.get("updated_securities"));
    }

    @Test
    public void feedFailureCollectedAndOtherSecurityStillUpdated() {
        FakeFeed bad = new FakeFeed("BAD");
        bad.fail = true;
        FakeFeed good = new FakeFeed("GOOD");
        good.historical = List.of(
                new LatestSecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        Security badSec = security("BAD", "BAD");
        Security goodSec = security("OKK", "GOOD");
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(badSec);
        client.addSecurity(goodSec);

        Map<String, Object> result = update(client, id -> "BAD".equals(id) ? bad : good);

        assertEquals(Boolean.TRUE, result.get("changed"));
        assertEquals(1, result.get("updated_securities"));
        assertEquals(1, errorsOf(result).size());
        assertTrue(errorsOf(result).get(0).contains("BAD"));
        assertEquals(1, goodSec.getPrices().size());
    }

    @Test
    public void replacePolicyDropsStalePrices() {
        FakeFeed feed = new FakeFeed("TEST");
        feed.policy = QuoteFeed.HistoricalUpdatePolicy.REPLACE;
        feed.historical = List.of(
                new LatestSecurityPrice(LocalDate.of(2024, 6, 3), 200_00000000L));
        Security sec = security("TST", "TEST");
        sec.addPrice(new SecurityPrice(LocalDate.of(2024, 1, 2), 100_00000000L));
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        Map<String, Object> result = update(client, id -> feed);

        assertEquals(Boolean.TRUE, result.get("changed"));
        assertEquals(1, sec.getPrices().size());
        assertEquals(LocalDate.of(2024, 6, 3), sec.getPrices().get(0).getDate());
    }

    @Test
    public void replaceWithFeedErrorsKeepsExistingPrices() {
        FakeFeed feed = new FakeFeed("TEST");
        feed.policy = QuoteFeed.HistoricalUpdatePolicy.REPLACE;
        feed.withDataError = true;
        feed.historical = List.of(
                new LatestSecurityPrice(LocalDate.of(2024, 6, 3), 200_00000000L));
        Security sec = security("TST", "TEST");
        sec.addPrice(new SecurityPrice(LocalDate.of(2024, 1, 2), 100_00000000L));
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        Map<String, Object> result = update(client, id -> feed);

        assertEquals(Boolean.FALSE, result.get("changed"));
        assertEquals(1, sec.getPrices().size());
        assertEquals(LocalDate.of(2024, 1, 2), sec.getPrices().get(0).getDate());
        assertFalse(errorsOf(result).isEmpty());
    }

    @Test
    public void latestUsesTickerSymbolLatestProperty() {
        FakeFeed feed = new FakeFeed("TEST");
        feed.latest = Optional.of(new LatestSecurityPrice(LocalDate.now(), 10_00000000L));
        Security sec = security("TST", "TEST");
        sec.setPropertyValue(SecurityProperty.Type.FEED,
                QuoteFeed.TICKER_SYMBOL_LATEST, "TST.X");
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        update(client, id -> feed);

        assertEquals("TST.X", feed.latestTickerSeen);
        assertEquals("TST", sec.getTickerSymbol());
    }

    @Test
    public void permanentErrorSecuritySkipped() {
        FakeFeed feed = new FakeFeed("TEST");
        feed.historical = List.of(
                new LatestSecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        Security sec = security("TST", "TEST");
        sec.getEphemeralData().setHasPermanentError();
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(sec);

        Map<String, Object> result = update(client, id -> feed);

        assertEquals(Boolean.FALSE, result.get("changed"));
        assertEquals(1, result.get("skipped_securities"));
        assertTrue(sec.getPrices().isEmpty());
    }

    @Test
    public void resolverErrorCollectedAndOtherSecurityStillUpdated() {
        FakeFeed good = new FakeFeed("GOOD");
        good.historical = List.of(
                new LatestSecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        Security badSec = security("BAD", "BAD");
        Security goodSec = security("OKK", "GOOD");
        Client client = new Client();
        client.setBaseCurrency("USD");
        client.addSecurity(badSec);
        client.addSecurity(goodSec);

        Map<String, Object> result = update(client, id -> {
            if ("BAD".equals(id)) {
                throw new ServiceConfigurationError("provider broke");
            }
            return good;
        });

        assertEquals(Boolean.TRUE, result.get("changed"));
        assertEquals(1, result.get("updated_securities"));
        assertEquals(1, errorsOf(result).size());
        assertTrue(errorsOf(result).get(0).contains("BAD"));
        assertTrue(errorsOf(result).get(0).contains("provider broke"));
        assertEquals(1, goodSec.getPrices().size());
    }

    @Test
    public void realResolverLoadsYahooAndManualFeeds() {
        assertNotNull(PpClient.quoteFeedProvider("YAHOO"));
        assertNotNull(PpClient.quoteFeedProvider(QuoteFeed.MANUAL));
        assertNotNull(PpClient.quoteFeedProvider("EODHISTORICALDATA"));
    }

    @Test
    public void eodFeedReceivesTrimmedApiKey() throws Exception {
        EODHistoricalDataQuoteFeed feed = new EODHistoricalDataQuoteFeed();
        PpClient.applyApiKey(feed, " test-key ");
        assertEquals("test-key", apiKeyOf(feed));

        PpClient.applyApiKey(feed, "   ");
        assertNull(apiKeyOf(feed));

        PpClient.applyApiKey(feed, null);
        assertNull(apiKeyOf(feed));
    }

    @Test
    public void apiKeyIsIgnoredForOtherFeeds() {
        PpClient.applyApiKey(new FakeFeed("other-feed"), "test-key");
    }

    private static Object apiKeyOf(EODHistoricalDataQuoteFeed feed) throws Exception {
        java.lang.reflect.Field field = EODHistoricalDataQuoteFeed.class.getDeclaredField("apiKey");
        field.setAccessible(true);
        return field.get(feed);
    }
}
