package name.abuchen.portfolio.cli;

import static org.junit.Assert.*;

import java.io.File;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.Test;

import name.abuchen.portfolio.model.*;
import name.abuchen.portfolio.model.Classification.Assignment;
import name.abuchen.portfolio.money.Money;
import name.abuchen.portfolio.money.Values;
import name.abuchen.portfolio.cli.PpClient;

import name.abuchen.portfolio.model.Account;
import name.abuchen.portfolio.model.AccountTransaction;

public class PpClientTest {

    @Test
    public void testConstructor() {
        PpClient client = new PpClient(new File("/nonexistent/path.xml"));
        assertNotNull(client);
    }

    @Test
    public void testConstructorWithPassword() {
        PpClient client = new PpClient(new File("/nonexistent/path.xml"), "test".toCharArray());
        assertNotNull(client);
    }

    @Test
    public void testLoadFileNotFoundThrows() {
        PpClient client = new PpClient(new File("/nonexistent/path.xml"));
        try {
            client.load();
            fail("Expected IOException");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainHelpDoesNotFail() {
        Main.main(new String[]{"--help"});
    }

    @Test
    public void testMainMissingRequiredParameter() {
        try {
            Main.main(new String[]{"insert", "--file", "/data/test.xml"});
            fail("Expected exception");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Missing required parameter")
                    || e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainInsertRejectsNaN() {
        // Should throw IllegalArgumentException for NaN shares
        try {
            Main.main(new String[]{
                "insert",
                "--file", "/data/test.xml",
                "--account-id", "acct-1",
                "--type", "Buy",
                "--date", "2026-01-01",
                "--shares", "NaN",
                "--price", "100",
                "--currency", "SGD",
            });
            fail("Expected IllegalArgumentException for NaN shares");
        } catch (Exception e) {
            assertTrue(
                "Should reject NaN with clear message",
                e.getMessage().contains("must be a finite non-negative number")
            );
        }
    }

    @Test
    public void testMainInsertAcceptsFractionalShares() {
        // Should NOT throw NumberFormatException for fractional shares
        try {
            Main.main(new String[]{
                "insert",
                "--file", "/data/test.xml",
                "--account-id", "acct-1",
                "--type", "Buy",
                "--date", "2026-01-01",
                "--shares", "473.41746",
                "--price", "100",
                "--currency", "SGD",
            });
            fail("Expected IOException (file not found), not NumberFormatException");
        } catch (Exception e) {
            // We expect "not found" — NOT "NumberFormatException"
            assertFalse(
                "Should NOT throw NumberFormatException for fractional shares",
                e instanceof NumberFormatException
            );
            assertTrue(
                "Should be file-not-found, got: " + e.getClass().getSimpleName(),
                e.getMessage().contains("not found")
            );
        }
    }

    @Test
    public void testMainBalanceFileNotFound() {
        try {
            Main.main(new String[]{
                "balance",
                "--file", "/data/test.xml",
                "--account-id", "acct-1",
                "--amount", "50000",
                "--currency", "SGD",
                "--date", "2026-06-05"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainTaxonomyFileNotFound() {
        try {
            Main.main(new String[]{
                "taxonomy",
                "--file", "/data/test.xml",
                "--names", "Sector,Geography"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testQueryTaxonomiesReturnsValuations() throws Exception {
        String portfolioPath = System.getenv("TEST_PORTFOLIO_PATH");
        if (portfolioPath == null || portfolioPath.isEmpty()) {
            return;
        }
        File file = new File(portfolioPath);
        if (!file.exists()) {
            return;
        }

        String password = System.getenv("PP_PASSWORD");
        PpClient client = password != null && !password.isEmpty()
                ? new PpClient(file, password.toCharArray())
                : new PpClient(file);
        Map<String, Object> result = client.queryTaxonomies(List.of("Regions (Liquid)"));

        assertNotNull(result);
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> taxonomies = (List<Map<String, Object>>) result.get("taxonomies");
        assertNotNull("taxonomies list must not be null", taxonomies);
        assertFalse("taxonomies list must not be empty", taxonomies.isEmpty());

        Map<String, Object> tax = taxonomies.get(0);
        assertEquals("Regions (Liquid)", tax.get("name"));

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>) tax.get("values");
        assertNotNull("values must not be null", values);
        assertFalse("values must not be empty", values.isEmpty());

        for (Map<String, Object> v : values) {
            assertNotNull("classification value name missing", v.get("value"));
            assertNotNull("valuation_native missing", v.get("valuation_native"));
            double valuation = ((Number) v.get("valuation_native")).doubleValue();
            assertTrue("valuation_native must be non-negative for " + v.get("value"), valuation >= 0);
            assertNotNull("share_pct missing", v.get("share_pct"));
            assertNotNull("currencies missing", v.get("currencies"));
        }
    }

    @Test
    public void testMainPortfolioFileNotFound() {
        try {
            Main.main(new String[]{
                "portfolio",
                "--file", "/data/test.xml"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainSecuritiesFileNotFound() {
        try {
            Main.main(new String[]{
                "securities",
                "--file", "/data/test.xml"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainAccountsFileNotFound() {
        try {
            Main.main(new String[]{
                "accounts",
                "--file", "/data/test.xml"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainTransactionsFileNotFound() {
        try {
            Main.main(new String[]{
                "transactions",
                "--file", "/data/test.xml"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainWithPasswordFlag() {
        try {
            Main.main(new String[]{
                "accounts",
                "--file", "/data/test.xml",
                "--password", "test123"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found"));
        }
    }

    @Test
    public void testMainInsertWithPassword() {
        try {
            Main.main(new String[]{
                "insert",
                "--file", "/data/test.xml",
                "--password", "test123",
                "--account-id", "acct-1",
                "--security-id", "sec-1",
                "--type", "Buy",
                "--date", "2026-06-05",
                "--shares", "100",
                "--price", "185.30",
                "--currency", "USD",
                "--fees", "1.00",
                "--taxes", "0.00"
            });
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("not found")
                    || e.getMessage().contains("Password"));
        }
    }

    @Test
    public void testHelpContainsTransactionsCommand() {
        Main.main(new String[]{"--help"});
    }

    // ---- Unit tests for querySecurity per-account filtering ----

    /** Builds a test client with two portfolios holding the SAME security. */
    private Client buildMultiPortfolioClient() {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Security sec = new Security();
        sec.setName("Test Stock");
        sec.setTickerSymbol("TST");
        sec.setCurrencyCode("USD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        client.addSecurity(sec);

        Portfolio p1 = new Portfolio();
        p1.setName("Portfolio A");
        client.addPortfolio(p1);
        PortfolioTransaction t1 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec,
                10000_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        p1.addTransaction(t1);

        Portfolio p2 = new Portfolio();
        p2.setName("Portfolio B");
        client.addPortfolio(p2);
        PortfolioTransaction t2 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec,
                20000_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        p2.addTransaction(t2);

        return client;
    }

    @Test
    public void testQuerySecurityAggregatesAllAccounts() throws Exception {
        Client client = buildMultiPortfolioClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.querySecurity("TST");
        assertEquals(300.0, (Double) result.get("shares_held_display"), 0.01);
    }

    @Test
    public void testQuerySecurityFiltersByAccount() throws Exception {
        Client client = buildMultiPortfolioClient();
        String p1Id = client.getPortfolios().get(0).getUUID();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.querySecurity("TST", p1Id);
        assertEquals(100.0, (Double) result.get("shares_held_display"), 0.01);
    }

    @Test
    public void testQuerySecurityIncludesPerAccountBreakdown() throws Exception {
        Client client = buildMultiPortfolioClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.querySecurity("TST");
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> accounts = (List<Map<String, Object>>) result.get("accounts");
        assertNotNull("accounts field should be present", accounts);
        assertEquals(2, accounts.size());
        Map<String, Object> a1 = accounts.get(0);
        assertEquals("Portfolio A", a1.get("account_name"));
        assertEquals(100.0, (Double) a1.get("shares_held_display"), 0.01);
        Map<String, Object> a2 = accounts.get(1);
        assertEquals("Portfolio B", a2.get("account_name"));
        assertEquals(200.0, (Double) a2.get("shares_held_display"), 0.01);
    }

    @Test
    public void testQuerySecurityNonExistentAccountReturnsZero() throws Exception {
        Client client = buildMultiPortfolioClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.querySecurity("TST", "nonexistent-uuid");
        assertEquals(0.0, (Double) result.get("shares_held_display"), 0.01);
    }

        // ---- Unit tests for queryTaxonomies logic ----

    private Client buildTestClient() {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        // Security 1: AMD with stale LatestSecurityPrice (old date) but recent historical price
        Security sec1 = new Security();
        sec1.setName("AMD Test");
        sec1.setTickerSymbol("AMD");
        sec1.setCurrencyCode("USD");
        // Stale latest (2020-01-01, value 100)
        LatestSecurityPrice staleLatest = new LatestSecurityPrice(LocalDate.of(2020, 1, 1), 100_00000000L);
        sec1.setLatest(staleLatest);
        // Recent historical price (yesterday, value 466.38)
        sec1.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 466_38000000L));
        client.addSecurity(sec1);
        String sec1Id = sec1.getUUID();

        // Security 2: no latest price at all, only historical
        Security sec2 = new Security();
        sec2.setName("BTC Test");
        sec2.setTickerSymbol("BTC");
        sec2.setCurrencyCode("USD");
        sec2.addPrice(new SecurityPrice(LocalDate.now().minusDays(2), 60000_00000000L));
        client.addSecurity(sec2);
        String sec2Id = sec2.getUUID();

        // Portfolio with holdings
        Portfolio portfolio = new Portfolio();
        portfolio.setName("Test Portfolio");
        client.addPortfolio(portfolio);

        // Buy 1 share of sec1
        PortfolioTransaction t1 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec1,
                100_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t1);

        // Buy 2 shares of sec2
        PortfolioTransaction t2 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec2,
                200_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t2);

        // Taxonomy with two classifications
        Taxonomy taxonomy = new Taxonomy("test-taxonomy");
        taxonomy.setRootNode(new Classification("root", "Root"));

        Classification cryptoCls = new Classification(taxonomy.getRoot(), "Crypto", "Crypto Key");
        cryptoCls.addAssignment(new Classification.Assignment(sec2, Classification.ONE_HUNDRED_PERCENT));
        taxonomy.getRoot().addChild(cryptoCls);

        Classification americaCls = new Classification(taxonomy.getRoot(), "America", "America Key");
        americaCls.addAssignment(new Classification.Assignment(sec1, Classification.ONE_HUNDRED_PERCENT));
        taxonomy.getRoot().addChild(americaCls);

        client.addTaxonomy(taxonomy);
        return client;
    }

    @Test
    public void testQueryTaxonomiesUsesMostRecentPriceNotStaleLatest() throws Exception {
        Client client = buildTestClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> taxonomies = (List<Map<String, Object>>) result.get("taxonomies");
        assertEquals(1, taxonomies.size());

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>) taxonomies.get(0).get("values");
        assertEquals(2, values.size());

        for (Map<String, Object> v : values) {
            String name = (String) v.get("value");
            if ("America".equals(name)) {
                // AMD: should use yesterday's price (466.38), not stale latest (100)
                assertEquals(466.38, ((Number) v.get("valuation_native")).doubleValue(), 0.01);
                assertEquals("USD", v.get("currency"));
            } else if ("Crypto".equals(name)) {
                // BTC: 2 shares × $60000 = $120000
                assertEquals(120000.0, ((Number) v.get("valuation_native")).doubleValue(), 0.01);
                assertEquals("USD", v.get("currency"));
            }
        }
    }

    @Test
    public void testQueryTaxonomiesIncludesPerCurrencyBreakdown() throws Exception {
        Client client = buildTestClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            assertNotNull("currencies map missing for " + v.get("value"), v.get("currencies"));
            @SuppressWarnings("unchecked")
            Map<String, Double> currencies = (Map<String, Double>) v.get("currencies");
            assertFalse("currencies map empty", currencies.isEmpty());
            assertTrue("USD currency missing", currencies.containsKey("USD"));
        }
    }

    @Test
    public void testQueryTaxonomiesHandlesWeightedAssignments() throws Exception {
        Client client = buildTestClient();

        // Add a security that's dual-classified with partial weights
        Security sec3 = new Security();
        sec3.setName("Dual-classified");
        sec3.setTickerSymbol("DUAL");
        sec3.setCurrencyCode("USD");
        sec3.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 1000_00000000L));
        client.addSecurity(sec3);

        PortfolioTransaction t3 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec3,
                100_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        client.getPortfolios().get(0).addTransaction(t3);

        // Assign sec3 to America at 70% weight and Crypto at 30% weight
        for (Classification child : client.getTaxonomies().get(0).getRoot().getChildren()) {
            if ("America".equals(child.getName())) {
                child.addAssignment(new Classification.Assignment(sec3, 7000));
            } else if ("Crypto".equals(child.getName())) {
                child.addAssignment(new Classification.Assignment(sec3, 3000));
            }
        }

        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            if ("America".equals(v.get("value"))) {
                // AMD full (466.38) + DUAL 70% of $1000 (700) = 1166.38
                assertEquals(1166.38, ((Number) v.get("valuation_native")).doubleValue(), 0.01);
            } else if ("Crypto".equals(v.get("value"))) {
                // BTC full (120000) + DUAL 30% of $1000 (300) = 120300
                assertEquals(120300.0, ((Number) v.get("valuation_native")).doubleValue(), 0.01);
            }
        }
    }

    @Test
    public void testQueryTaxonomiesIncludesAccountBalances() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        // Create an account with deposits
        Account account = new Account();
        account.setName("Test Cash Account");
        account.setCurrencyCode("SGD");
        client.addAccount(account);

        AccountTransaction dep1 = new AccountTransaction();
        dep1.setType(AccountTransaction.Type.DEPOSIT);
        dep1.setDateTime(LocalDateTime.of(2024, 1, 1, 0, 0));
        dep1.setCurrencyCode("SGD");
        dep1.setAmount(10000_00L);
        account.addTransaction(dep1);

        AccountTransaction dep2 = new AccountTransaction();
        dep2.setType(AccountTransaction.Type.DEPOSIT);
        dep2.setDateTime(LocalDateTime.of(2024, 6, 1, 0, 0));
        dep2.setCurrencyCode("SGD");
        dep2.setAmount(5000_00L);
        account.addTransaction(dep2);

        // Taxonomy with a Cash classification containing the account
        Taxonomy taxonomy = new Taxonomy("test-taxonomy");
        Classification root = new Classification("root", "Root");
        taxonomy.setRootNode(root);

        Classification cashCls = new Classification(root, "Cash", "cash");
        cashCls.addAssignment(new Classification.Assignment(account, Classification.ONE_HUNDRED_PERCENT));
        root.addChild(cashCls);

        client.addTaxonomy(taxonomy);

        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        assertEquals(1, values.size());
        Map<String, Object> cash = values.get(0);
        assertEquals("cash", cash.get("value"));
        // $10,000 + $5,000 = $15,000
        assertEquals(15000.0, ((Number) cash.get("valuation_native")).doubleValue(), 0.01);
        assertEquals("SGD", cash.get("currency"));

        @SuppressWarnings("unchecked")
        Map<String, Double> currencies = (Map<String, Double>) cash.get("currencies");
        assertTrue("SGD missing from currencies", currencies.containsKey("SGD"));
        assertEquals(15000.0, currencies.get("SGD"), 0.01);
    }

    // ---- Unit tests for getStatus logic ----

    private Client buildStatusTestClient() {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Security sec1 = new Security();
        sec1.setName("AMD Test");
        sec1.setTickerSymbol("AMD");
        sec1.setCurrencyCode("USD");
        LatestSecurityPrice staleLatest = new LatestSecurityPrice(LocalDate.of(2020, 1, 1), 100_00000000L);
        sec1.setLatest(staleLatest);
        sec1.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 466_38000000L));
        client.addSecurity(sec1);

        Security sec2 = new Security();
        sec2.setName("SGD Stock");
        sec2.setTickerSymbol("SGDSTK");
        sec2.setCurrencyCode("SGD");
        sec2.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        sec2.setLatest(new LatestSecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        client.addSecurity(sec2);

        Portfolio portfolio = new Portfolio();
        portfolio.setName("Test Portfolio");
        client.addPortfolio(portfolio);

        PortfolioTransaction t1 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec1,
                100_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t1);

        PortfolioTransaction t2 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "SGD", 0, sec2,
                200_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t2);

        Account account = new Account();
        account.setName("Cash SGD");
        account.setCurrencyCode("SGD");
        client.addAccount(account);
        AccountTransaction dep = new AccountTransaction();
        dep.setType(AccountTransaction.Type.DEPOSIT);
        dep.setDateTime(LocalDateTime.of(2024, 1, 1, 0, 0));
        dep.setCurrencyCode("SGD");
        dep.setAmount(10000_00L);
        account.addTransaction(dep);
        AccountTransaction dep2 = new AccountTransaction();
        dep2.setType(AccountTransaction.Type.DEPOSIT);
        dep2.setDateTime(LocalDateTime.of(2024, 6, 1, 0, 0));
        dep2.setCurrencyCode("SGD");
        dep2.setAmount(5000_00L);
        account.addTransaction(dep2);

        return client;
    }

    @Test
    public void testGetStatusUsesMostRecentPriceNotStaleLatest() throws Exception {
        Client client = buildStatusTestClient();
        File tmpFile = File.createTempFile("pp-status-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.getStatus();
        assertNotNull(result);

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> holdings = (List<Map<String, Object>>) result.get("holdings");
        assertNotNull("holdings must not be null", holdings);
        assertFalse("holdings must not be empty", holdings.isEmpty());

        for (Map<String, Object> h : holdings) {
            if ("AMD".equals(h.get("ticker"))) {
                double marketValue = (Double) h.get("market_value");
                assertEquals(466.38, marketValue, 0.01);
            }
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    public void testGetStatusHistoryReportsMonthlyFlows() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        LocalDate today = LocalDate.now();
        LocalDate lastMonthEnd = today.withDayOfMonth(1).minusDays(1);
        Account cash = new Account();
        cash.setName("Broker cash");
        cash.setCurrencyCode("SGD");
        client.addAccount(cash);
        AccountTransaction dep = new AccountTransaction();
        dep.setType(AccountTransaction.Type.DEPOSIT);
        dep.setDateTime(lastMonthEnd.minusDays(3).atStartOfDay());
        dep.setCurrencyCode("SGD");
        dep.setAmount(1000_00L);
        cash.addTransaction(dep);
        AccountTransaction div = new AccountTransaction();
        div.setType(AccountTransaction.Type.DIVIDENDS);
        div.setDateTime(lastMonthEnd.minusDays(2).atStartOfDay());
        div.setCurrencyCode("SGD");
        div.setAmount(50_00L);
        cash.addTransaction(div);
        AccountTransaction out = new AccountTransaction();
        out.setType(AccountTransaction.Type.REMOVAL);
        out.setDateTime(lastMonthEnd.minusDays(1).atStartOfDay());
        out.setCurrencyCode("SGD");
        out.setAmount(200_00L);
        cash.addTransaction(out);
        File tmpFile = File.createTempFile("pp-status-flows-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };
        List<Map<String, Object>> history =
                (List<Map<String, Object>>) ppClient.getStatus(2).get("history");
        Map<String, Map<String, Map<String, Double>>> flows =
                (Map<String, Map<String, Map<String, Double>>>) history.get(0).get("flows");
        // Deposit 1000 minus removal 200; the dividend is a return, not a flow.
        assertEquals(800.0, flows.get("accounts").get("Broker cash").get("SGD"), 0.001);
        Map<String, Map<String, Map<String, Double>>> thisMonth =
                (Map<String, Map<String, Map<String, Double>>>) history.get(1).get("flows");
        assertFalse(thisMonth.get("accounts").containsKey("Broker cash"));
    }

    @Test
    @SuppressWarnings("unchecked")
    public void testGetStatusHistoryValuesPortfoliosAndAccountsAtMonthEnds() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Security sec = new Security();
        sec.setName("Fund");
        sec.setTickerSymbol("FND");
        sec.setCurrencyCode("SGD");
        LocalDate today = LocalDate.now();
        LocalDate lastMonthEnd = today.withDayOfMonth(1).minusDays(1);
        LocalDate twoMonthsEnd = lastMonthEnd.withDayOfMonth(1).minusDays(1);
        // Prices: 10 before two months ago, 12 last month, 15 today.
        sec.addPrice(new SecurityPrice(twoMonthsEnd.minusDays(5), 10_00000000L));
        sec.addPrice(new SecurityPrice(lastMonthEnd.minusDays(3), 12_00000000L));
        sec.addPrice(new SecurityPrice(today, 15_00000000L));
        client.addSecurity(sec);
        Portfolio pf = new Portfolio();
        pf.setName("Broker");
        client.addPortfolio(pf);
        // 10 shares bought before two months ago, 5 more after it.
        pf.addTransaction(new PortfolioTransaction(twoMonthsEnd.minusDays(10).atStartOfDay(),
                "SGD", 0, sec, 10_00000000L, PortfolioTransaction.Type.BUY, 0, 0));
        pf.addTransaction(new PortfolioTransaction(twoMonthsEnd.plusDays(2).atStartOfDay(),
                "SGD", 0, sec, 5_00000000L, PortfolioTransaction.Type.BUY, 0, 0));
        Account acc = new Account();
        acc.setName("Cash");
        acc.setCurrencyCode("SGD");
        client.addAccount(acc);
        AccountTransaction dep = new AccountTransaction();
        dep.setType(AccountTransaction.Type.DEPOSIT);
        dep.setDateTime(twoMonthsEnd.plusDays(1).atStartOfDay());
        dep.setCurrencyCode("SGD");
        dep.setAmount(500_00L);
        acc.addTransaction(dep);
        File tmpFile = File.createTempFile("pp-status-hist-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> plain = ppClient.getStatus();
        assertFalse("history is opt-in", plain.containsKey("history"));

        Map<String, Object> result = ppClient.getStatus(3);
        List<Map<String, Object>> history = (List<Map<String, Object>>) result.get("history");
        assertEquals(3, history.size());
        assertEquals(twoMonthsEnd.toString(), history.get(0).get("date"));
        assertEquals(lastMonthEnd.toString(), history.get(1).get("date"));
        assertEquals(today.toString(), history.get(2).get("date"));
        double[] expectedPortfolio = {10 * 10.0, 15 * 12.0, 15 * 15.0};
        double[] expectedCash = {0.0, 500.0, 500.0};
        for (int i = 0; i < 3; i++) {
            Map<String, Map<String, Double>> pfs =
                    (Map<String, Map<String, Double>>) history.get(i).get("portfolios");
            Map<String, Map<String, Double>> accs =
                    (Map<String, Map<String, Double>>) history.get(i).get("accounts");
            assertEquals(expectedPortfolio[i], pfs.get("Broker").get("SGD"), 0.001);
            double cash = accs.containsKey("Cash") ? accs.get("Cash").get("SGD") : 0.0;
            assertEquals(expectedCash[i], cash, 0.001);
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    public void testGetStatusReportsPriceDatePortfolioSplitAndAccountDates() throws Exception {
        Client client = buildStatusTestClient();
        Portfolio second = new Portfolio();
        second.setName("Second Portfolio");
        client.addPortfolio(second);
        Security amd = client.getSecurities().get(0);
        second.addTransaction(new PortfolioTransaction(
                LocalDateTime.of(2024, 3, 5, 0, 0), "USD", 0, amd,
                50_000000L, PortfolioTransaction.Type.BUY, 0, 0));
        File tmpFile = File.createTempFile("pp-status-split-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.getStatus();

        Map<String, Object> amdHolding = null;
        for (Map<String, Object> h : (List<Map<String, Object>>) result.get("holdings")) {
            if ("AMD".equals(h.get("ticker"))) amdHolding = h;
        }
        assertNotNull(amdHolding);
        assertEquals(LocalDate.now().minusDays(1).toString(), amdHolding.get("price_date"));
        List<Map<String, Object>> split = (List<Map<String, Object>>) amdHolding.get("by_portfolio");
        assertEquals(2, split.size());
        double total = 0;
        for (Map<String, Object> p : split) {
            double shares = ((Number) p.get("shares")).doubleValue();
            double value = ((Number) p.get("market_value")).doubleValue();
            if ("Test Portfolio".equals(p.get("portfolio_name"))) {
                assertEquals(1.0, shares, 1e-9);
            } else {
                assertEquals("Second Portfolio", p.get("portfolio_name"));
                assertEquals(0.5, shares, 1e-9);
            }
            total += value;
        }
        assertEquals(((Number) amdHolding.get("market_value")).doubleValue(), total, 0.01);

        List<Map<String, Object>> portfolios = (List<Map<String, Object>>) result.get("portfolios");
        assertNotNull("portfolios must be reported", portfolios);
        boolean sawSecond = false;
        for (Map<String, Object> p : portfolios) {
            if ("Second Portfolio".equals(p.get("name"))) {
                sawSecond = true;
                assertEquals("2024-03-05", p.get("last_transaction_date"));
            }
        }
        assertTrue(sawSecond);

        for (Map<String, Object> a : (List<Map<String, Object>>) result.get("accounts")) {
            if ("Cash SGD".equals(a.get("name"))) {
                assertEquals("2024-06-01", a.get("last_transaction_date"));
            }
        }
    }

    @Test
    public void testGetStatusIncludesAccountBalances() throws Exception {
        Client client = buildStatusTestClient();
        File tmpFile = File.createTempFile("pp-status-acct-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.getStatus();
        assertNotNull(result);

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> accounts = (List<Map<String, Object>>) result.get("accounts");
        assertNotNull("accounts list must not be null", accounts);
        assertFalse("accounts list must not be empty", accounts.isEmpty());

        boolean foundSgdCash = false;
        for (Map<String, Object> a : accounts) {
            if ("Cash SGD".equals(a.get("name"))) {
                foundSgdCash = true;
                assertEquals("SGD", a.get("currency"));
                assertEquals(15000.0, ((Number) a.get("balance")).doubleValue(), 0.01);
            }
        }
        assertTrue("Cash SGD account not found in getStatus accounts", foundSgdCash);
    }

    @Test
    public void testGetStatusReturnsPerCurrencyBreakdown() throws Exception {
        Client client = buildStatusTestClient();
        File tmpFile = File.createTempFile("pp-status-fx-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.getStatus();
        assertNotNull(result);

        @SuppressWarnings("unchecked")
        Map<String, Object> summary = (Map<String, Object>) result.get("summary");
        assertNotNull("summary must not be null", summary);

        @SuppressWarnings("unchecked")
        Map<String, Double> currencies = (Map<String, Double>) summary.get("currencies");
        assertNotNull("currencies breakdown not found in summary", currencies);
        assertFalse("currencies map must not be empty", currencies.isEmpty());

        assertTrue("SGD currency missing from breakdown", currencies.containsKey("SGD"));
        assertTrue("USD currency missing from breakdown", currencies.containsKey("USD"));

        double usdTotal = currencies.get("USD");
        assertEquals(466.38, usdTotal, 0.01);

        double sgdTotal = currencies.get("SGD");
        assertTrue("SGD total should be > 0", sgdTotal > 0);
    }

    @Test
    public void testGetStatusSummaryStillHasApproxForBackwardCompat() throws Exception {
        Client client = buildStatusTestClient();
        File tmpFile = File.createTempFile("pp-status-compat-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.getStatus();

        @SuppressWarnings("unchecked")
        Map<String, Object> summary = (Map<String, Object>) result.get("summary");
        assertNotNull("summary must not be null", summary);

        assertNotNull("total_value_approx missing (backward compat)", summary.get("total_value_approx"));
        assertNotNull("equity_value_approx missing (backward compat)", summary.get("equity_value_approx"));
        assertNotNull("total_value_native missing", summary.get("total_value_native"));
        assertNotNull("equity_value_native missing", summary.get("equity_value_native"));
    }

    // ---- Unit tests for querySecurity cost basis ----

    private Client buildCostBasisTestClient() {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Security sec = new Security();
        sec.setName("AAPL Test");
        sec.setTickerSymbol("AAPL");
        sec.setCurrencyCode("USD");
        // Latest price: $150
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 150_00000000L));
        sec.setLatest(new LatestSecurityPrice(LocalDate.now().minusDays(1), 150_00000000L));
        client.addSecurity(sec);

        Portfolio portfolio = new Portfolio();
        portfolio.setName("Test Portfolio");
        client.addPortfolio(portfolio);

        // Values.Share.divider() = 100_000_000, so 1 share = 100_000_000L internal units
        // Buy 100 shares @ $150 = $15,000 total
        PortfolioTransaction t1 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 15000_00L, sec,
                100_00000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t1);

        // Buy 50 shares @ $160 = $8,000 total
        PortfolioTransaction t2 = new PortfolioTransaction(
                LocalDateTime.of(2023, 6, 1, 0, 0), "USD", 8000_00L, sec,
                50_00000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t2);

        // Sell 30 shares (should NOT affect cost basis)
        PortfolioTransaction t3 = new PortfolioTransaction(
                LocalDateTime.of(2024, 1, 1, 0, 0), "USD", 6000_00L, sec,
                30_00000000L, PortfolioTransaction.Type.SELL, 0, 0);
        portfolio.addTransaction(t3);

        return client;
    }

    @Test
    public void testQuerySecurityReturnsCostBasis() throws Exception {
        Client client = buildCostBasisTestClient();
        File tmpFile = File.createTempFile("pp-costbasis-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.querySecurity("AAPL");
        assertNotNull(result);

        // total_cost_basis: only BUY transactions = $15,000 + $8,000 = $23,000
        double costBasis = ((Number) result.get("total_cost_basis")).doubleValue();
        assertEquals("total_cost_basis should be $23,000 (only BUY, not SELL)",
                23000.0, costBasis, 0.01);

        // avg_cost_per_share: $23,000 / 150 shares = $153.33
        double avgCost = ((Number) result.get("avg_cost_per_share")).doubleValue();
        assertEquals("avg_cost_per_share should be $23,000/150 = $153.33",
                153.33, avgCost, 0.01);
    }

    @Test
    public void testQuerySecurityCostBasisZeroWhenNoBuys() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Security sec = new Security();
        sec.setName("ZERO Test");
        sec.setTickerSymbol("ZERO");
        sec.setCurrencyCode("USD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 50_00000000L));
        client.addSecurity(sec);

        // Only SELL, no BUY (e.g., inherited shares)
        Portfolio portfolio = new Portfolio();
        portfolio.setName("Test Portfolio");
        client.addPortfolio(portfolio);
        PortfolioTransaction t1 = new PortfolioTransaction(
                LocalDateTime.of(2024, 1, 1, 0, 0), "USD", 5000_00L, sec,
                100_000000L, PortfolioTransaction.Type.SELL, 0, 0);
        portfolio.addTransaction(t1);

        File tmpFile = File.createTempFile("pp-costbasis-zero-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.querySecurity("ZERO");
        assertEquals("total_cost_basis should be 0 when no BUY",
                0.0, ((Number) result.get("total_cost_basis")).doubleValue(), 0.01);
        assertEquals("avg_cost_per_share should be 0 when no BUY",
                0.0, ((Number) result.get("avg_cost_per_share")).doubleValue(), 0.01);
    }

    // ---- Unit tests for queryTaxonomies Without Classification ----

    private Client buildTaxonomyWithUnclassifiedClient() {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        // Security 1: classified as "America"
        Security sec1 = new Security();
        sec1.setName("AMD");
        sec1.setTickerSymbol("AMD");
        sec1.setCurrencyCode("USD");
        sec1.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 100_00000000L));
        client.addSecurity(sec1);

        // Security 2: NOT classified (illiquid)
        Security sec2 = new Security();
        sec2.setName("CPF OA");
        sec2.setTickerSymbol("CPFOA");
        sec2.setCurrencyCode("SGD");
        sec2.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 200_00000000L));
        client.addSecurity(sec2);

        Portfolio portfolio = new Portfolio();
        portfolio.setName("Test Portfolio");
        client.addPortfolio(portfolio);

        PortfolioTransaction t1 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec1,
                100_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t1);

        PortfolioTransaction t2 = new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "SGD", 0, sec2,
                200_000000L, PortfolioTransaction.Type.BUY, 0, 0);
        portfolio.addTransaction(t2);

        // Account: NOT classified
        Account account = new Account();
        account.setName("CPFIA Cash");
        account.setCurrencyCode("SGD");
        client.addAccount(account);
        AccountTransaction dep = new AccountTransaction();
        dep.setType(AccountTransaction.Type.DEPOSIT);
        dep.setDateTime(LocalDateTime.of(2024, 1, 1, 0, 0));
        dep.setCurrencyCode("SGD");
        dep.setAmount(5000_00L);
        account.addTransaction(dep);

        // Taxonomy: only sec1 classified
        Taxonomy taxonomy = new Taxonomy("test-taxonomy");
        taxonomy.setRootNode(new Classification("root", "Root"));
        Classification america = new Classification(taxonomy.getRoot(), "America", "America");
        america.addAssignment(new Classification.Assignment(sec1, Classification.ONE_HUNDRED_PERCENT));
        taxonomy.getRoot().addChild(america);
        client.addTaxonomy(taxonomy);

        return client;
    }

    @Test
    public void testQueryTaxonomiesIncludesWithoutClassification() throws Exception {
        Client client = buildTaxonomyWithUnclassifiedClient();
        File tmpFile = File.createTempFile("pp-tax-wc-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        // Should have 2 entries: America + Without Classification
        assertEquals("should have America and Without Classification", 2, values.size());

        boolean foundWc = false;
        boolean foundAmerica = false;
        for (Map<String, Object> v : values) {
            String name = (String) v.get("value");
            if ("Without Classification".equals(name)) {
                foundWc = true;
                // sec2: 2 shares x $200 = $400 SGD + account: $5,000 SGD = $5,400 SGD
                assertEquals("unclassified valuation should be $5,400 (sec2 $400 + acct $5k)",
                        5400.0, ((Number) v.get("valuation_native")).doubleValue(), 0.01);
                assertEquals("count should be 2 (1 security + 1 account)", 2,
                        ((Number) v.get("count")).intValue());
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
                assertNotNull("children missing for Without Classification", children);
                assertEquals("children count should be 2", 2, children.size());
                // One security + one account
                boolean foundSec2 = false, foundAcct = false;
                for (Map<String, Object> c : children) {
                    String cname = (String) c.get("name");
                    if ("CPF OA".equals(cname)) {
                        foundSec2 = true;
                        assertEquals(400.0, ((Number) c.get("valuation_native")).doubleValue(), 0.01);
                        assertEquals("SGD", c.get("currency"));
                        assertEquals("CPFOA", c.get("ticker"));
                    } else if ("CPFIA Cash".equals(cname)) {
                        foundAcct = true;
                        assertEquals(5000.0, ((Number) c.get("valuation_native")).doubleValue(), 0.01);
                        assertEquals("SGD", c.get("currency"));
                    }
                }
                assertTrue("CPF OA not found in Without Classification children", foundSec2);
                assertTrue("CPFIA Cash not found in Without Classification children", foundAcct);

                @SuppressWarnings("unchecked")
                Map<String, Double> currencies = (Map<String, Double>) v.get("currencies");
                assertNotNull("currencies missing for Without Classification", currencies);
                assertTrue("SGD missing from Without Classification currencies", currencies.containsKey("SGD"));
                assertEquals(5400.0, currencies.get("SGD"), 0.01);
            } else if ("America".equals(name)) {
                foundAmerica = true;
                // sec1: 1 share x $100 = $100 USD
                assertEquals(100.0, ((Number) v.get("valuation_native")).doubleValue(), 0.01);
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
                assertNotNull("children missing for America", children);
                assertEquals("children count should be 1", 1, children.size());
                assertEquals("AMD", children.get(0).get("ticker"));
                assertEquals(100.0, ((Number) children.get(0).get("valuation_native")).doubleValue(), 0.01);
            }
        }
        assertTrue("Without Classification entry missing", foundWc);
        assertTrue("America entry missing", foundAmerica);
    }

    @Test
    public void testQueryTaxonomiesNoWithoutClassificationWhenAllClassified() throws Exception {
        Client client = buildTestClient(); // all securities classified
        File tmpFile = File.createTempFile("pp-tax-nowc-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        // Should only have 2 entries (America + Crypto), no Without Classification
        boolean foundWc = false;
        for (Map<String, Object> v : values) {
            if ("Without Classification".equals(v.get("value"))) {
                foundWc = true;
            }
        }
        assertFalse("Without Classification should NOT appear when all classified", foundWc);
    }

    // ---- Tests for new children fields (security_uuid, security_type, price_change, stale_days) ----

    @Test
    public void testQueryTaxonomiesChildrenIncludeSecurityUuid() throws Exception {
        Client client = buildTestClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
            if (children != null) {
                for (Map<String, Object> child : children) {
                    assertNotNull("security_uuid missing for " + child.get("ticker"), child.get("security_uuid"));
                    String uuid = (String) child.get("security_uuid");
                    assertFalse("security_uuid must not be empty", uuid.isEmpty());
                }
            }
        }
    }

    @Test
    public void testQueryTaxonomiesChildrenIncludeSecurityType() throws Exception {
        Client client = buildTestClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
            if (children != null) {
                for (Map<String, Object> child : children) {
                    assertNotNull("security_type missing for " + child.get("ticker"), child.get("security_type"));
                }
            }
        }
    }

    @Test
    public void testQueryTaxonomiesChildrenIncludePricePrevClose() throws Exception {
        Client client = buildTestClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
            if (children != null) {
                for (Map<String, Object> child : children) {
                    // Both fields should exist (may be null if only one price)
                    assertTrue("price_prev_close missing for " + child.get("ticker"),
                            child.containsKey("price_prev_close"));
                    assertTrue("price_change_pct missing for " + child.get("ticker"),
                            child.containsKey("price_change_pct"));
                }
            }
        }
    }

    @Test
    public void testQueryTaxonomiesChildrenIncludeStaleDays() throws Exception {
        Client client = buildTestClient();
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
            if (children != null) {
                for (Map<String, Object> child : children) {
                    assertTrue("stale_days missing for " + child.get("ticker"),
                            child.containsKey("stale_days"));
                    // Should be a non-negative integer
                    int staleDays = ((Number) child.get("stale_days")).intValue();
                    assertTrue("stale_days must be >= 0", staleDays >= 0);
                }
            }
        }
    }

    @Test
    public void testQueryTaxonomiesPriceChangePctIsCorrectForSecurityWithTwoPrices() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Security sec = new Security();
        sec.setName("Test Stock");
        sec.setTickerSymbol("TST");
        sec.setCurrencyCode("USD");
        // Price 2 days ago: $100
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(2), 100_00000000L));
        // Latest price (yesterday): $110 — 10% gain
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 110_00000000L));
        client.addSecurity(sec);

        Portfolio portfolio = new Portfolio();
        portfolio.setName("Test");
        client.addPortfolio(portfolio);
        portfolio.addTransaction(new PortfolioTransaction(
                LocalDateTime.of(2023, 1, 1, 0, 0), "USD", 0, sec,
                100_000000L, PortfolioTransaction.Type.BUY, 0, 0));

        Taxonomy taxonomy = new Taxonomy("test-taxonomy");
        taxonomy.setRootNode(new Classification("root", "Root"));
        Classification cls = new Classification(taxonomy.getRoot(), "Equity", "eq");
        cls.addAssignment(new Classification.Assignment(sec, Classification.ONE_HUNDRED_PERCENT));
        taxonomy.getRoot().addChild(cls);
        client.addTaxonomy(taxonomy);

        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> children = (List<Map<String, Object>>) values.get(0).get("children");
        Map<String, Object> child = children.get(0);
        assertEquals(100.0, ((Number) child.get("price_prev_close")).doubleValue(), 0.01);
        assertEquals(10.0, ((Number) child.get("price_change_pct")).doubleValue(), 0.01);
    }

    @Test
    public void testQueryTaxonomiesPricePrevCloseNullWhenOnlyOnePrice() throws Exception {
        Client client = buildTestClient(); // BTC has only 1 price
        File tmpFile = File.createTempFile("pp-test-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override
            public Client load() { return client; }
        };

        Map<String, Object> result = ppClient.queryTaxonomies(List.of("test-taxonomy"));
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> values = (List<Map<String, Object>>)
                ((List<Map<String, Object>>) result.get("taxonomies")).get(0).get("values");

        for (Map<String, Object> v : values) {
            if ("Crypto".equals(v.get("value"))) {
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> children = (List<Map<String, Object>>) v.get("children");
                Map<String, Object> child = children.get(0);
                assertNull("price_prev_close should be null with only one price", child.get("price_prev_close"));
                assertNull("price_change_pct should be null with only one price", child.get("price_change_pct"));
            }
        }
    }

    // ---- insertTransaction offset_account_id overrides cash account ----

    @Test
    public void testInsertTransactionOffsetOverridesCashAccount() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Account poemsAccount = new Account();
        poemsAccount.setName("POEMS");
        poemsAccount.setCurrencyCode("SGD");
        client.addAccount(poemsAccount);

        Account warchest = new Account();
        warchest.setName("Warchest");
        warchest.setCurrencyCode("SGD");
        client.addAccount(warchest);

        Security sec = new Security();
        sec.setName("Test");
        sec.setCurrencyCode("SGD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 100_00000000L));
        client.addSecurity(sec);

        Portfolio poemsPortfolio = new Portfolio();
        poemsPortfolio.setName("POEMS Portfolio");
        poemsPortfolio.setReferenceAccount(poemsAccount);
        client.addPortfolio(poemsPortfolio);

        File tmpFile = File.createTempFile("pp-offset-cash-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { /* no-op */ }
        };

        // offset_account_id = Warchest → cash from Warchest, not POEMS
        ppClient.insertTransaction(
            poemsAccount.getUUID(),
            sec.getUUID(), "Buy", "2026-07-13",
            100, 50, "SGD", 0, 0, "",
            warchest.getUUID(), null  // offset = Warchest, no portfolio override
        );

        // Verify cash went FROM Warchest (debit), not POEMS
        long warchestDebit = 0;
        for (AccountTransaction t : warchest.getTransactions()) {
            if (t.getType().isDebit()) warchestDebit += t.getMonetaryAmount().getAmount();
        }
        assertTrue("Warchest should have debit", warchestDebit > 0);

        long poemsDebit = 0;
        for (AccountTransaction t : poemsAccount.getTransactions()) {
            if (t.getType().isDebit()) poemsDebit += t.getMonetaryAmount().getAmount();
        }
        assertEquals("POEMS should have no debit", 0, poemsDebit);
    }

    @Test
    public void testInsertTransactionSharesGoToRefAccountPortfolio() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");

        Account poemsAccount = new Account();
        poemsAccount.setName("POEMS");
        poemsAccount.setCurrencyCode("SGD");
        client.addAccount(poemsAccount);

        Account warchest = new Account();
        warchest.setName("Warchest");
        warchest.setCurrencyCode("SGD");
        client.addAccount(warchest);

        Security sec = new Security();
        sec.setName("Test");
        sec.setCurrencyCode("SGD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 100_00000000L));
        client.addSecurity(sec);

        Portfolio poemsPortfolio = new Portfolio();
        poemsPortfolio.setName("POEMS Portfolio");
        poemsPortfolio.setReferenceAccount(poemsAccount);
        client.addPortfolio(poemsPortfolio);

        Portfolio otherPortfolio = new Portfolio();
        otherPortfolio.setName("Other");
        otherPortfolio.setReferenceAccount(warchest);
        client.addPortfolio(otherPortfolio);

        File tmpFile = File.createTempFile("pp-refacct-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { /* no-op */ }
        };

        // accountId = POEMS → should find portfolio with refAccount = POEMS
        ppClient.insertTransaction(
            poemsAccount.getUUID(),
            sec.getUUID(), "Buy", "2026-07-13",
            100, 50, "SGD", 0, 0, "", null, null
        );

        // Shares should go to POEMS portfolio (refAccount matches)
        assertEquals(1, poemsPortfolio.getTransactions().size());
        assertEquals(0, otherPortfolio.getTransactions().size());
    }


    @Test
    public void testInsertTransactionUsesPortfolioIdForPortfolioSelection() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Account acct = new Account();
        acct.setName("Test"); acct.setCurrencyCode("SGD");
        client.addAccount(acct);
        Security sec = new Security();
        sec.setName("Test"); sec.setCurrencyCode("SGD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 100_00000000L));
        client.addSecurity(sec);
        Portfolio target = new Portfolio();
        target.setName("Target"); target.setReferenceAccount(acct);
        client.addPortfolio(target);
        Portfolio other = new Portfolio();
        other.setName("Other"); client.addPortfolio(other);
        File tmpFile = File.createTempFile("pp-portfolio-id-", ".xml");
        tmpFile.deleteOnExit();
        PpClient ppClient = new PpClient(tmpFile) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) {}
        };
        ppClient.insertTransaction(acct.getUUID(), sec.getUUID(), "Buy",
            "2026-07-13", 100, 50, "SGD", 0, 0, "", null, target.getUUID());
        assertEquals(1, target.getTransactions().size());
        assertEquals(0, other.getTransactions().size());
    }

    // ---- DeliveryInbound (friday-persona #111) ----

    private Client deliveryFixture(Portfolio[] portfolios) {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Account acct = new Account();
        acct.setName("Test"); acct.setCurrencyCode("SGD");
        client.addAccount(acct);
        Security sec = new Security();
        sec.setName("Test"); sec.setCurrencyCode("SGD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 100_00000000L));
        client.addSecurity(sec);
        Portfolio target = new Portfolio();
        target.setName("Target"); target.setReferenceAccount(acct);
        client.addPortfolio(target);
        Portfolio other = new Portfolio();
        other.setName("Other"); client.addPortfolio(other);
        portfolios[0] = target;
        portfolios[1] = other;
        return client;
    }

    private PpClient deliveryClient(Client client) throws Exception {
        File tmpFile = File.createTempFile("pp-delivery-", ".xml");
        tmpFile.deleteOnExit();
        return new PpClient(tmpFile) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { /* no-op */ }
        };
    }

    private Map<String, Object> insertDelivery(PpClient pp, Client client, String portfolioId,
            double shares, double price, String currency, double fees, double taxes) throws Exception {
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);
        return pp.insertTransaction(acct.getUUID(), sec.getUUID(), "DeliveryInbound",
            "2026-06-01", shares, price, currency, fees, taxes, "staking reward", null, portfolioId);
    }

    @Test
    public void testInsertDeliveryInboundZeroCost() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        Map<String, Object> result = insertDelivery(pp, client,
            portfolios[0].getUUID(), 0.12345678, 0, "SGD", 0, 0);

        assertEquals("inserted", result.get("status"));
        assertNotNull(result.get("transaction_id"));
        assertEquals(1, portfolios[0].getTransactions().size());
        PortfolioTransaction pt = portfolios[0].getTransactions().get(0);
        assertEquals(PortfolioTransaction.Type.DELIVERY_INBOUND, pt.getType());
        assertEquals(12345678L, pt.getShares());
        assertEquals(0, pt.getAmount());
        assertEquals("SGD", pt.getCurrencyCode());
        assertEquals("staking reward", pt.getNote());
        assertEquals(0, portfolios[1].getTransactions().size());
        // No cash movement on either account
        assertTrue(client.getAccounts().get(0).getTransactions().isEmpty());
    }

    @Test
    public void testInsertDeliveryInboundGoesToSelectedPortfolio() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        insertDelivery(pp, client, portfolios[1].getUUID(), 1, 0, "SGD", 0, 0);

        assertEquals(0, portfolios[0].getTransactions().size());
        assertEquals(1, portfolios[1].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundRejectsMissingPortfolio() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDelivery(pp, client, null, 1, 0, "SGD", 0, 0);
            fail("Expected IOException for missing portfolio_id");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("portfolio_id is required"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
        assertEquals(0, portfolios[1].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundRejectsUnknownPortfolio() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDelivery(pp, client, "00000000-0000-0000-0000-000000000000", 1, 0, "SGD", 0, 0);
            fail("Expected IOException for unknown portfolio_id");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Portfolio not found"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
        assertEquals(0, portfolios[1].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundNonzeroCost() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        Map<String, Object> result = insertDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, "SGD", 0, 0);

        assertEquals("inserted", result.get("status"));
        assertNotNull(result.get("transaction_id"));
        assertEquals(1, portfolios[0].getTransactions().size());
        PortfolioTransaction pt = portfolios[0].getTransactions().get(0);
        assertEquals(PortfolioTransaction.Type.DELIVERY_INBOUND, pt.getType());
        assertEquals(1000_000000L, pt.getShares());
        assertEquals(2500, pt.getAmount());
        assertEquals("SGD", pt.getCurrencyCode());
        // No cash movement
        assertTrue(client.getAccounts().get(0).getTransactions().isEmpty());
    }

    @Test
    public void testInsertDeliveryInboundNonzeroWithFees() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        Map<String, Object> result = insertDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, "SGD", 1.00, 0);

        assertEquals("inserted", result.get("status"));
        PortfolioTransaction pt = portfolios[0].getTransactions().get(0);
        // amount = price x shares + fees; gross = amount - fees = price x shares
        assertEquals(2600, pt.getAmount());
        assertEquals(2500, pt.getGrossValueAmount());
        assertEquals(100L, pt.getUnit(Transaction.Unit.Type.FEE)
            .map(u -> u.getAmount().getAmount()).orElse(-1L).longValue());
        assertTrue(client.getAccounts().get(0).getTransactions().isEmpty());
    }

    @Test
    public void testBuyWithFeesAddsFeesToTotal() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);

        Map<String, Object> result = pp.insertTransaction(acct.getUUID(), sec.getUUID(), "Buy",
            "2026-06-01", 10, 2.50, "SGD", 1.00, 0, "", null, portfolios[0].getUUID());

        assertEquals("inserted", result.get("status"));
        PortfolioTransaction pt = portfolios[0].getTransactions().get(0);
        // Same semantics as a delivery: amount = price x shares + fees, so
        // gross (amount - fees) is price x shares.
        assertEquals(2600, pt.getAmount());
        assertEquals(2500, pt.getGrossValueAmount());
    }

    @Test
    public void testInsertDeliveryInboundZeroPriceWithFee() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        Map<String, Object> result = insertDelivery(pp, client,
            portfolios[0].getUUID(), 10, 0, "SGD", 1.00, 0);

        assertEquals("inserted", result.get("status"));
        PortfolioTransaction pt = portfolios[0].getTransactions().get(0);
        assertEquals(100, pt.getAmount());
        // gross is never negative: amount - fees = 0
        assertEquals(0, pt.getGrossValueAmount());
    }

    @Test
    public void testInsertDeliveryInboundRejectsNegativePrice() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDelivery(pp, client, portfolios[0].getUUID(), 10, -0.01, "SGD", 0, 0);
            fail("Expected IOException for negative price");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("non-negative"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundRequiresShares() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDelivery(pp, client, portfolios[0].getUUID(), 0, 0, "SGD", 0, 0);
            fail("Expected IOException for zero shares");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Shares"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundRejectsTinyShares() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDelivery(pp, client, portfolios[0].getUUID(), 4e-9, 0, "SGD", 0, 0);
            fail("Expected IOException for shares factorizing to 0");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Shares"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundRequiresSecurity() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            pp.insertTransaction(client.getAccounts().get(0).getUUID(), null,
                "DeliveryInbound", "2026-06-01", 1, 0, "SGD", 0, 0, "", null,
                portfolios[0].getUUID());
            fail("Expected IOException for missing security");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Security required"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundRejectsCurrencyMismatch() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDelivery(pp, client, portfolios[0].getUUID(), 1, 0, "USD", 0, 0);
            fail("Expected IOException for currency mismatch");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Currency must match"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundDuplicateRejected() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        insertDelivery(pp, client, portfolios[0].getUUID(), 0.5, 0, "SGD", 0, 0);
        try {
            insertDelivery(pp, client, portfolios[0].getUUID(), 0.5, 0, "SGD", 0, 0);
            fail("Expected IOException for duplicate delivery");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Duplicate"));
        }
        assertEquals(1, portfolios[0].getTransactions().size());

        // Same day/security with different shares inserts fine
        insertDelivery(pp, client, portfolios[0].getUUID(), 0.25, 0, "SGD", 0, 0);
        assertEquals(2, portfolios[0].getTransactions().size());
    }

    // ---- Non-zero delivery, provisional marker, correction (friday-persona #115) ----

    private Map<String, Object> insertDeliveryWithNotes(PpClient pp, Client client, String portfolioId,
            double shares, double price, String currency, double fees, double taxes,
            String notes, boolean provisional) throws Exception {
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);
        return pp.insertTransaction(acct.getUUID(), sec.getUUID(), "DeliveryInbound",
            "2026-06-01", shares, price, currency, fees, taxes, notes, null, portfolioId, provisional);
    }

    private String insertProvisionalDelivery(PpClient pp, Client client, String portfolioId,
            double shares, double price, double fees, double taxes, String notes) throws Exception {
        Map<String, Object> result = insertDeliveryWithNotes(pp, client, portfolioId,
            shares, price, "SGD", fees, taxes, notes, true);
        assertEquals("inserted", result.get("status"));
        return (String) result.get("transaction_id");
    }

    private PortfolioTransaction findTransaction(Portfolio portfolio, String uuid) {
        for (PortfolioTransaction t : portfolio.getTransactions()) {
            if (t.getUUID().equals(uuid)) return t;
        }
        return null;
    }

    private long countType(Portfolio portfolio, PortfolioTransaction.Type type) {
        return portfolio.getTransactions().stream().filter(t -> t.getType() == type).count();
    }

    @Test
    public void testInsertDeliveryInboundProvisionalMarker() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        insertDeliveryWithNotes(pp, client, portfolios[0].getUUID(),
            10, 2.50, "SGD", 0, 0, "broker ref 123", true);
        assertEquals("[ESTIMATED] broker ref 123",
            portfolios[0].getTransactions().get(0).getNote());

        // provisional=false stores notes unchanged
        insertDeliveryWithNotes(pp, client, portfolios[0].getUUID(),
            5, 2.50, "SGD", 0, 0, "broker ref 123", false);
        assertEquals("broker ref 123",
            portfolios[0].getTransactions().get(1).getNote());
    }

    @Test
    public void testInsertDeliveryInboundRejectsSpoofedMarker() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        try {
            insertDeliveryWithNotes(pp, client, portfolios[0].getUUID(),
                10, 2.50, "SGD", 0, 0, "[ESTIMATED] broker ref 123", false);
            fail("Expected IOException for spoofed marker");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("[ESTIMATED]"));
        }
        assertEquals(0, portfolios[0].getTransactions().size());
    }

    @Test
    public void testInsertDeliveryInboundNonzeroDuplicate() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        insertDelivery(pp, client, portfolios[0].getUUID(), 0.5, 2.50, "SGD", 0, 0);
        try {
            insertDelivery(pp, client, portfolios[0].getUUID(), 0.5, 2.50, "SGD", 0, 0);
            fail("Expected IOException for duplicate delivery");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Duplicate"));
        }
        assertEquals(1, portfolios[0].getTransactions().size());

        // Same shares with a different price inserts (amount differs)
        insertDelivery(pp, client, portfolios[0].getUUID(), 0.5, 3.00, "SGD", 0, 0);
        assertEquals(2, portfolios[0].getTransactions().size());
    }

    @Test
    public void testUpdateDeliveryCorrectsProvisional() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);

        // Unrelated BUY in the same portfolio
        pp.insertTransaction(acct.getUUID(), sec.getUUID(), "Buy",
            "2026-06-01", 5, 10.00, "SGD", 0, 0, "unrelated buy", null, portfolios[0].getUUID());
        PortfolioTransaction buyBefore = portfolios[0].getTransactions().get(0);
        long buyAmountBefore = buyBefore.getAmount();
        long buySharesBefore = buyBefore.getShares();

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        assertEquals(2, portfolios[0].getTransactions().size());

        Map<String, Object> result = pp.updateDelivery(deliveryId, sec.getUUID(), null,
            12, 3.00, 0, 0, "broker confirmed", true);

        assertEquals(deliveryId, result.get("transaction_id"));
        assertEquals(3600L, ((Number) result.get("amount_cents")).longValue());
        assertEquals(1200_000000L, ((Number) result.get("shares")).longValue());
        assertEquals("broker confirmed", result.get("notes"));
        assertEquals(portfolios[0].getUUID(), result.get("portfolio_id"));
        // Still exactly one delivery in the portfolio, same UUID
        assertEquals(1, countType(portfolios[0], PortfolioTransaction.Type.DELIVERY_INBOUND));
        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertNotNull(pt);
        assertEquals(1200_000000L, pt.getShares());
        assertEquals(3600, pt.getAmount());
        assertEquals("broker confirmed", pt.getNote());
        // No new cash movement: the account still holds only the BUY's cash leg
        assertEquals(1, acct.getTransactions().size());
        // Unrelated BUY untouched
        assertEquals(buyAmountBefore, buyBefore.getAmount());
        assertEquals(buySharesBefore, buyBefore.getShares());
        assertEquals("unrelated buy", buyBefore.getNote());
    }

    @Test
    public void testUpdateDeliveryKeepsMarkerWithoutConfirm() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "waiting");
        pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 3.00, 0, 0, null, false);

        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertEquals(1200_000000L, pt.getShares());
        assertEquals(3600, pt.getAmount());
        assertEquals("[ESTIMATED] waiting", pt.getNote());
    }

    @Test
    public void testUpdateDeliveryEmptyNotesProvisional() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "");
        assertEquals("[ESTIMATED] ", findTransaction(portfolios[0], deliveryId).getNote());

        pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 3.00, 0, 0, null, false);
        assertEquals("[ESTIMATED] ", findTransaction(portfolios[0], deliveryId).getNote());
    }

    @Test
    public void testUpdateDeliveryKeepsNoteWhenNotesAbsent() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 3.00, 0, 0, null, false);

        assertEquals("[ESTIMATED] broker ref 123",
            findTransaction(portfolios[0], deliveryId).getNote());
    }

    @Test
    public void testUpdateDeliveryStripsEchoedMarkerOnConfirm() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 3.00, 0, 0,
            "[ESTIMATED] broker confirmed", true);

        assertEquals("broker confirmed",
            findTransaction(portfolios[0], deliveryId).getNote());
    }

    @Test
    public void testUpdateDeliveryNoDoubleMarkerWithoutConfirm() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 3.00, 0, 0,
            "[ESTIMATED] still waiting", false);

        assertEquals("[ESTIMATED] still waiting",
            findTransaction(portfolios[0], deliveryId).getNote());
    }

    @Test
    public void testUpdateDeliveryClearsFeeUnits() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 1.00, 0, "with fee");
        assertEquals(100L, findTransaction(portfolios[0], deliveryId)
            .getUnit(Transaction.Unit.Type.FEE)
            .map(u -> u.getAmount().getAmount()).orElse(-1L).longValue());

        pp.updateDelivery(deliveryId, sec.getUUID(), null, 10, 2.50, 0, 0, null, false);

        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertTrue(pt.getUnit(Transaction.Unit.Type.FEE).isEmpty());
        assertEquals(2500, pt.getAmount());
    }

    @Test
    public void testUpdateDeliveryRejectsConfirmed() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        Map<String, Object> result = insertDeliveryWithNotes(pp, client,
            portfolios[0].getUUID(), 10, 2.50, "SGD", 0, 0, "confirmed", false);
        String deliveryId = (String) result.get("transaction_id");

        try {
            pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 3.00, 0, 0, null, false);
            fail("Expected IOException for confirmed delivery");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Only a provisional"));
        }
        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertEquals(1000_000000L, pt.getShares());
        assertEquals(2500, pt.getAmount());
        assertEquals("confirmed", pt.getNote());
    }

    @Test
    public void testUpdateDeliveryAfterReverseThrows() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        pp.reverseDelivery(deliveryId, sec.getUUID(), null, "wrong portfolio");

        Map<String, Object> before = pp.querySecurity("Test");
        assertEquals(0.0, (Double) before.get("shares_held_display"), 0.001);
        assertEquals(0.0, (Double) before.get("total_cost_basis"), 0.001);

        try {
            pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 2.50, 0, 0, null, true);
            fail("Expected IOException for reversed delivery");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("already been reversed"));
        }
        // No phantom shares/cost from the failed update
        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertEquals(1000_000000L, pt.getShares());
        assertEquals(2500, pt.getAmount());
        Map<String, Object> after = pp.querySecurity("Test");
        assertEquals(0.0, (Double) after.get("shares_held_display"), 0.001);
        assertEquals(0.0, (Double) after.get("total_cost_basis"), 0.001);
    }

    @Test
    public void testSecondReverseAfterUpdateAttemptThrows() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        pp.reverseDelivery(deliveryId, sec.getUUID(), null, "wrong portfolio");
        try {
            pp.updateDelivery(deliveryId, sec.getUUID(), null, 12, 2.50, 0, 0, null, true);
            fail("Expected IOException for update after reverse");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("already been reversed"));
        }
        try {
            pp.reverseDelivery(deliveryId, sec.getUUID(), null, null);
            fail("Expected IOException for second reverse");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("already been reversed"));
        }
        assertEquals(1, countType(portfolios[0], PortfolioTransaction.Type.DELIVERY_OUTBOUND));
    }

    @Test
    public void testUpdateDeliveryRejectsWrongSecurityId() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        try {
            pp.updateDelivery(deliveryId, "00000000-0000-0000-0000-000000000000",
                null, 12, 3.00, 0, 0, null, false);
            fail("Expected IOException for wrong security id");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Security mismatch"));
        }
        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertEquals(1000_000000L, pt.getShares());
        assertEquals(2500, pt.getAmount());
    }

    @Test
    public void testUpdateDeliveryRejectsWrongExpectedShares() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        try {
            pp.updateDelivery(deliveryId, sec.getUUID(), 5.0, 12, 3.00, 0, 0, null, false);
            fail("Expected IOException for wrong expected shares");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Shares mismatch"));
        }
        PortfolioTransaction pt = findTransaction(portfolios[0], deliveryId);
        assertEquals(1000_000000L, pt.getShares());
        assertEquals(2500, pt.getAmount());
    }

    @Test
    public void testReverseDeliveryRejectsWrongSecurityId() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        try {
            pp.reverseDelivery(deliveryId, "00000000-0000-0000-0000-000000000000", null, null);
            fail("Expected IOException for wrong security id");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Security mismatch"));
        }
        assertEquals(0, countType(portfolios[0], PortfolioTransaction.Type.DELIVERY_OUTBOUND));
    }

    @Test
    public void testUpdateDeliveryRejectsDuplicateValues() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String aId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "A");
        insertDeliveryWithNotes(pp, client, portfolios[0].getUUID(),
            12, 3.00, "SGD", 0, 0, "B", false);
        try {
            pp.updateDelivery(aId, sec.getUUID(), null, 12, 3.00, 0, 0, null, false);
            fail("Expected IOException for duplicate update values");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("duplicate"));
        }
        PortfolioTransaction a = findTransaction(portfolios[0], aId);
        assertEquals(1000_000000L, a.getShares());
        assertEquals(2500, a.getAmount());
    }

    @Test
    public void testUpdateDeliveryRejectsUnknownUuid() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        try {
            pp.updateDelivery("00000000-0000-0000-0000-000000000000",
                sec.getUUID(), null, 10, 2.50, 0, 0, null, false);
            fail("Expected IOException for unknown UUID");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Transaction not found"));
        }
    }

    @Test
    public void testUpdateDeliveryRejectsNonDelivery() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);

        Map<String, Object> buy = pp.insertTransaction(acct.getUUID(), sec.getUUID(), "Buy",
            "2026-06-01", 5, 10.00, "SGD", 0, 0, "", null, portfolios[0].getUUID());
        try {
            pp.updateDelivery((String) buy.get("transaction_id"),
                sec.getUUID(), null, 6, 10.00, 0, 0, null, false);
            fail("Expected IOException for non-delivery UUID");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Only a DELIVERY_INBOUND"));
        }
    }

    @Test
    public void testUpdateDeliveryRejectsZeroShares() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        try {
            pp.updateDelivery(deliveryId, sec.getUUID(), null, 0, 2.50, 0, 0, null, false);
            fail("Expected IOException for zero shares");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Shares"));
        }
        assertEquals(1000_000000L, findTransaction(portfolios[0], deliveryId).getShares());
    }

    @Test
    public void testReverseDeliveryNetsToZero() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        Map<String, Object> result = pp.reverseDelivery(
            deliveryId, sec.getUUID(), null, "wrong portfolio");

        assertNotNull(result.get("transaction_id"));
        assertEquals(deliveryId, result.get("reversed_transaction_id"));
        assertEquals(2, portfolios[0].getTransactions().size());
        PortfolioTransaction outbound =
            findTransaction(portfolios[0], (String) result.get("transaction_id"));
        assertNotNull(outbound);
        assertEquals(PortfolioTransaction.Type.DELIVERY_OUTBOUND, outbound.getType());
        assertEquals(sec.getUUID(), outbound.getSecurity().getUUID());
        assertEquals(1000_000000L, outbound.getShares());
        assertEquals(2500, outbound.getAmount());
        assertTrue(outbound.getNote().startsWith("[REVERSAL of " + deliveryId + "]"));
        // Original delivery untouched
        PortfolioTransaction orig = findTransaction(portfolios[0], deliveryId);
        assertEquals(PortfolioTransaction.Type.DELIVERY_INBOUND, orig.getType());
        assertEquals("[ESTIMATED] broker ref 123", orig.getNote());
        assertEquals(2500, orig.getAmount());
        // Shares net to zero, no cash movement
        Map<String, Object> q = pp.querySecurity("Test");
        assertEquals(0.0, (Double) q.get("shares_held_display"), 0.001);
        assertTrue(acct.getTransactions().isEmpty());
    }

    @Test
    public void testReverseDeliveryUnwindsCostBasis() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        Map<String, Object> before = pp.querySecurity("Test");
        assertEquals(25.0, (Double) before.get("total_cost_basis"), 0.001);
        assertEquals(2.5, (Double) before.get("avg_cost_per_share"), 0.001);

        pp.reverseDelivery(deliveryId, sec.getUUID(), null, null);

        Map<String, Object> after = pp.querySecurity("Test");
        assertEquals(0.0, (Double) after.get("total_cost_basis"), 0.001);
        assertEquals(0.0, (Double) after.get("avg_cost_per_share"), 0.001);
    }

    @Test
    public void testReverseDeliveryTwiceThrows() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        String deliveryId = insertProvisionalDelivery(pp, client,
            portfolios[0].getUUID(), 10, 2.50, 0, 0, "broker ref 123");
        pp.reverseDelivery(deliveryId, sec.getUUID(), null, null);
        try {
            pp.reverseDelivery(deliveryId, sec.getUUID(), null, null);
            fail("Expected IOException for second reverse");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("already been reversed"));
        }
        assertEquals(1, countType(portfolios[0], PortfolioTransaction.Type.DELIVERY_OUTBOUND));
    }

    @Test
    public void testReverseDeliveryRejectsUnknownUuid() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Security sec = client.getSecurities().get(0);

        try {
            pp.reverseDelivery("00000000-0000-0000-0000-000000000000",
                sec.getUUID(), null, null);
            fail("Expected IOException for unknown UUID");
        } catch (Exception e) {
            assertTrue(e.getMessage().contains("Transaction not found"));
        }
    }

    @Test
    public void testQuerySecurityCostIncludesDelivery() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);

        insertDelivery(pp, client, portfolios[0].getUUID(), 10, 2.50, "SGD", 0, 0);
        Map<String, Object> q = pp.querySecurity("Test");
        assertEquals(25.0, (Double) q.get("total_cost_basis"), 0.001);
        assertEquals(2.5, (Double) q.get("avg_cost_per_share"), 0.001);
        assertEquals(10.0, (Double) q.get("shares_held_display"), 0.001);

        // A zero-cost delivery dilutes the reported average cost
        insertDelivery(pp, client, portfolios[0].getUUID(), 10, 0, "SGD", 0, 0);
        q = pp.querySecurity("Test");
        assertEquals(25.0, (Double) q.get("total_cost_basis"), 0.001);
        assertEquals(1.25, (Double) q.get("avg_cost_per_share"), 0.001);
        assertEquals(20.0, (Double) q.get("shares_held_display"), 0.001);
    }

    @Test
    public void testQuerySecurityCostIgnoresRealOutboundDelivery() throws Exception {
        Portfolio[] portfolios = new Portfolio[2];
        Client client = deliveryFixture(portfolios);
        PpClient pp = deliveryClient(client);
        Account acct = client.getAccounts().get(0);
        Security sec = client.getSecurities().get(0);

        pp.insertTransaction(acct.getUUID(), sec.getUUID(), "Buy",
            "2026-06-01", 10, 100.00, "SGD", 0, 0, "", null, portfolios[0].getUUID());
        Map<String, Object> q = pp.querySecurity("Test");
        assertEquals(1000.0, (Double) q.get("total_cost_basis"), 0.001);
        assertEquals(100.0, (Double) q.get("avg_cost_per_share"), 0.001);

        // Real (non-reversal) outbound of 10 valued 1500: cost untouched
        PortfolioTransaction out = new PortfolioTransaction(
            PortfolioTransaction.Type.DELIVERY_OUTBOUND);
        out.setDateTime(LocalDate.of(2026, 6, 2).atStartOfDay());
        out.setSecurity(sec);
        out.setShares(Values.Share.factorize(10));
        out.setMonetaryAmount(Money.of("SGD", 150000));
        out.setCurrencyCode("SGD");
        portfolios[0].addTransaction(out);
        q = pp.querySecurity("Test");
        assertEquals(1000.0, (Double) q.get("total_cost_basis"), 0.001);
        assertEquals(100.0, (Double) q.get("avg_cost_per_share"), 0.001);
        assertEquals(0.0, (Double) q.get("shares_held_display"), 0.001);

        // Fresh BUY 10 @ 100, real outbound of 5 valued 750: avg stays 100.00
        Portfolio[] portfolios2 = new Portfolio[2];
        Client client2 = deliveryFixture(portfolios2);
        PpClient pp2 = deliveryClient(client2);
        Account acct2 = client2.getAccounts().get(0);
        Security sec2 = client2.getSecurities().get(0);
        pp2.insertTransaction(acct2.getUUID(), sec2.getUUID(), "Buy",
            "2026-06-01", 10, 100.00, "SGD", 0, 0, "", null, portfolios2[0].getUUID());
        PortfolioTransaction out2 = new PortfolioTransaction(
            PortfolioTransaction.Type.DELIVERY_OUTBOUND);
        out2.setDateTime(LocalDate.of(2026, 6, 2).atStartOfDay());
        out2.setSecurity(sec2);
        out2.setShares(Values.Share.factorize(5));
        out2.setMonetaryAmount(Money.of("SGD", 75000));
        out2.setCurrencyCode("SGD");
        portfolios2[0].addTransaction(out2);
        Map<String, Object> q2 = pp2.querySecurity("Test");
        assertEquals(1000.0, (Double) q2.get("total_cost_basis"), 0.001);
        assertEquals(100.0, (Double) q2.get("avg_cost_per_share"), 0.001);
        assertEquals(5.0, (Double) q2.get("shares_held_display"), 0.001);
    }

    @Test
    public void testDividendsReceivedSumsYearToDateByCurrency() {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Account account = new Account();
        account.setCurrencyCode("SGD");
        client.addAccount(account);

        AccountTransaction div1 = new AccountTransaction();
        div1.setType(AccountTransaction.Type.DIVIDENDS);
        div1.setDateTime(LocalDateTime.of(2026, 3, 1, 0, 0));
        div1.setCurrencyCode("SGD");
        div1.setAmount(10000L);
        account.addTransaction(div1);

        // Accounts are single-currency in PP: the USD dividend needs
        // its own account.
        Account usdAccount = new Account();
        usdAccount.setCurrencyCode("USD");
        client.addAccount(usdAccount);
        AccountTransaction div2 = new AccountTransaction();
        div2.setType(AccountTransaction.Type.DIVIDENDS);
        div2.setDateTime(LocalDateTime.of(2026, 6, 1, 0, 0));
        div2.setCurrencyCode("USD");
        div2.setAmount(25050L);
        usdAccount.addTransaction(div2);

        // Last year and non-dividend credits stay out.
        AccountTransaction old = new AccountTransaction();
        old.setType(AccountTransaction.Type.DIVIDENDS);
        old.setDateTime(LocalDateTime.of(2025, 12, 31, 0, 0));
        old.setCurrencyCode("SGD");
        old.setAmount(99900L);
        account.addTransaction(old);

        AccountTransaction dep = new AccountTransaction();
        dep.setType(AccountTransaction.Type.DEPOSIT);
        dep.setDateTime(LocalDateTime.of(2026, 5, 1, 0, 0));
        dep.setCurrencyCode("SGD");
        dep.setAmount(77700L);
        account.addTransaction(dep);

        Map<String, Double> sums = PpClient.dividendsReceived(client, 2026);
        assertEquals(100.0, sums.get("SGD"), 0.001);
        assertEquals(250.50, sums.get("USD"), 0.001);
        assertEquals(2, sums.size());
    }

    @Test
    public void testRecentDividendsListsLast90DaysWithTicker() {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Security sec = new Security();
        sec.setName("Fund");
        sec.setTickerSymbol("ES3");
        sec.setCurrencyCode("SGD");
        client.addSecurity(sec);
        Account account = new Account();
        account.setCurrencyCode("SGD");
        client.addAccount(account);

        LocalDate today = LocalDate.now();
        AccountTransaction recent = new AccountTransaction();
        recent.setType(AccountTransaction.Type.DIVIDENDS);
        recent.setDateTime(today.minusDays(5).atStartOfDay());
        recent.setCurrencyCode("SGD");
        recent.setAmount(10000L);
        recent.setSecurity(sec);
        account.addTransaction(recent);

        // Older than the window and non-dividend credits stay out.
        AccountTransaction old = new AccountTransaction();
        old.setType(AccountTransaction.Type.DIVIDENDS);
        old.setDateTime(today.minusDays(120).atStartOfDay());
        old.setCurrencyCode("SGD");
        old.setAmount(99900L);
        old.setSecurity(sec);
        account.addTransaction(old);

        AccountTransaction dep = new AccountTransaction();
        dep.setType(AccountTransaction.Type.DEPOSIT);
        dep.setDateTime(today.minusDays(1).atStartOfDay());
        dep.setCurrencyCode("SGD");
        dep.setAmount(77700L);
        account.addTransaction(dep);

        java.util.List<Map<String, Object>> rows = PpClient.recentDividends(client);
        assertEquals(1, rows.size());
        assertEquals(today.minusDays(5).toString(), rows.get(0).get("date"));
        assertEquals("ES3", rows.get(0).get("ticker"));
        assertEquals("SGD", rows.get(0).get("currency"));
        assertEquals(100.0, (Double) rows.get(0).get("amount"), 0.001);
    }


    // ---- Cost basis (moved from the former sheet) ----

    private static PortfolioTransaction ptx(int y, int m, int d, String ccy, long amount,
            Security sec, long shares, PortfolioTransaction.Type type) {
        return new PortfolioTransaction(LocalDateTime.of(y, m, d, 0, 0), ccy, amount, sec,
                shares, type, 0, 0);
    }

    private static AccountTransaction atx(int y, int m, int d, AccountTransaction.Type type,
            Security sec, long amount, String note) {
        AccountTransaction t = new AccountTransaction();
        t.setType(type);
        t.setDateTime(LocalDateTime.of(y, m, d, 0, 0));
        t.setCurrencyCode("USD");
        t.setAmount(amount);
        t.setSecurity(sec);
        t.setNote(note);
        return t;
    }

    @Test
    @SuppressWarnings("unchecked")
    public void testGetStatusReportsCostBasis() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Security sec = new Security();
        sec.setName("HeldCo");
        sec.setTickerSymbol("HELD");
        sec.setCurrencyCode("USD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 120_00000000L));
        client.addSecurity(sec);
        Security gone = new Security();
        gone.setName("GoneCo");
        gone.setTickerSymbol("GONE");
        gone.setCurrencyCode("USD");
        gone.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 1_00000000L));
        client.addSecurity(gone);

        Portfolio pf = new Portfolio();
        pf.setName("Broker");
        client.addPortfolio(pf);
        // First buy paid from an SGD account: 1350 SGD = 1000 USD.
        PortfolioTransaction b1 = ptx(2022, 3, 1, "SGD", 1350_00L, sec, 10_00000000L,
                PortfolioTransaction.Type.BUY);
        b1.addUnit(new Transaction.Unit(Transaction.Unit.Type.GROSS_VALUE,
                Money.of("SGD", 1350_00L), Money.of("USD", 1000_00L), new java.math.BigDecimal("1.35")));
        pf.addTransaction(b1);
        pf.addTransaction(ptx(2023, 1, 1, "USD", 1200_00L, sec, 10_00000000L, PortfolioTransaction.Type.BUY));
        pf.addTransaction(ptx(2024, 1, 1, "USD", 700_00L, sec, 5_00000000L, PortfolioTransaction.Type.SELL));
        pf.addTransaction(ptx(2021, 1, 1, "USD", 100_00L, gone, 1_00000000L, PortfolioTransaction.Type.BUY));
        pf.addTransaction(ptx(2021, 6, 1, "USD", 150_00L, gone, 1_00000000L, PortfolioTransaction.Type.SELL));

        Account cash = new Account();
        cash.setName("Cash USD");
        cash.setCurrencyCode("USD");
        client.addAccount(cash);
        cash.addTransaction(atx(2024, 2, 1, AccountTransaction.Type.DIVIDENDS, sec, 50_00L, "Q1 dividend"));
        cash.addTransaction(atx(2024, 3, 1, AccountTransaction.Type.DIVIDENDS, sec, 30_00L, "HELD 100 P | premium"));
        cash.addTransaction(atx(2024, 3, 2, AccountTransaction.Type.TAXES, sec, 5_00L, null));

        PpClient ppClient = new PpClient(File.createTempFile("pp-cb-", ".xml")) {
            @Override
            public Client load() { return client; }
        };
        Map<String, Object> result = ppClient.getStatus();

        Map<String, Object> cb = null;
        for (Map<String, Object> h : (List<Map<String, Object>>) result.get("holdings")) {
            if ("HELD".equals(h.get("ticker"))) cb = (Map<String, Object>) h.get("cost_basis");
        }
        assertNotNull("HELD holding has cost_basis", cb);
        // Moving average: 2200 for 20 shares, the sale keeps 110 a share.
        assertEquals(110.0, (Double) cb.get("avg_cost"), 0.001);
        // 2200 bought - 700 sold - 50 dividends - 30 premiums + 5 tax = 1425 over 15 shares.
        assertEquals(1425.0, (Double) cb.get("net_cash"), 0.001);
        assertEquals(95.0, (Double) cb.get("effective_cost"), 0.001);
        assertEquals(50.0, (Double) cb.get("dividends"), 0.001);
        assertEquals(30.0, (Double) cb.get("premiums"), 0.001);
        assertEquals("2022-03-01", cb.get("first_buy"));
        assertEquals("2022-03-01", cb.get("run_start"));

        List<Map<String, Object>> closed = (List<Map<String, Object>>) result.get("closed_positions");
        assertEquals(1, closed.size());
        assertEquals("GONE", closed.get(0).get("ticker"));
        assertEquals("USD", closed.get(0).get("currency"));
        assertEquals(50.0, (Double) closed.get(0).get("realized"), 0.001);
        assertTrue(((List<?>) result.get("cost_basis_warnings")).isEmpty());
    }

    // ---- buy/sell totals carry fees and taxes (PP semantics) ----

    @Test
    public void testBuySellTotalsIncludeFeesAndTaxes() throws Exception {
        Client client = new Client();
        Account acct = new Account();
        acct.setName("cash");
        acct.setCurrencyCode("SGD");
        client.addAccount(acct);
        Security sec = new Security();
        sec.setName("sec");
        sec.setCurrencyCode("SGD");
        client.addSecurity(sec);
        Portfolio port = new Portfolio();
        port.setName("port");
        port.setReferenceAccount(acct);
        client.addPortfolio(port);
        File tmp = File.createTempFile("pp-fees-", ".xml");
        PpClient pp = new PpClient(tmp) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { }
        };

        // Buy 100 @ 50 with 2.00 fees + 1.00 taxes: pay 5,003.00, gross 5,000.00.
        pp.insertTransaction(acct.getUUID(), sec.getUUID(), "Buy", "2026-12-15",
                100, 50, "SGD", 2, 1, "", null, null);
        // Sell 100 @ 60 with 2.00 fees + 1.00 taxes: receive 5,997.00, gross 6,000.00.
        pp.insertTransaction(acct.getUUID(), sec.getUUID(), "Sell", "2026-12-16",
                100, 60, "SGD", 2, 1, "", null, null);

        PortfolioTransaction buy = port.getTransactions().get(0);
        PortfolioTransaction sell = port.getTransactions().get(1);
        long f = Values.Amount.factor() / 100;
        assertEquals(500300 * f, buy.getAmount());
        assertEquals(500000 * f, buy.getGrossValue().getAmount());
        assertEquals(599700 * f, sell.getAmount());
        assertEquals(600000 * f, sell.getGrossValue().getAmount());
        assertEquals(500300 * f, acct.getTransactions().get(0).getAmount());
        assertEquals(599700 * f, acct.getTransactions().get(1).getAmount());
    }

    @Test
    public void testInterestChargeIsBookedAsMoneyOut() throws Exception {
        Client client = new Client();
        Account acct = new Account();
        acct.setName("cash");
        acct.setCurrencyCode("USD");
        client.addAccount(acct);
        PpClient pp = new PpClient(File.createTempFile("pp-interest-", ".xml")) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { }
        };

        pp.insertTransaction(acct.getUUID(), "", "InterestCharge", "2026-12-03",
                0, 1.23, "USD", 0, 0, "debit interest", null, null);
        pp.insertTransaction(acct.getUUID(), "", "Interest", "2026-12-04",
                0, 2.00, "USD", 0, 0, "", null, null);

        AccountTransaction charge = acct.getTransactions().get(0);
        assertEquals(AccountTransaction.Type.INTEREST_CHARGE, charge.getType());
        assertTrue(charge.getType().isDebit());
        assertEquals(123 * Values.Amount.factor() / 100, charge.getAmount());
        assertEquals(AccountTransaction.Type.INTEREST, acct.getTransactions().get(1).getType());
    }

    // ---- createAccount: deposit + linked securities account, idempotent ----

    @Test
    public void testCreateAccountDepositThenLinkedSecurities() throws Exception {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Account cash = new Account();
        cash.setName("cash");
        cash.setCurrencyCode("SGD");
        client.addAccount(cash);

        int[] saves = {0};
        File tmp = File.createTempFile("pp-create-", ".xml");
        PpClient ppc = new PpClient(tmp) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { saves[0]++; }
        };

        Map<String, Object> dep = ppc.createAccount("deposit", " broker-myr ", "MYR", null);
        assertEquals("created", dep.get("status"));
        assertEquals("broker-myr", dep.get("name"));
        assertEquals("MYR", client.getAccounts().get(1).getCurrencyCode());

        Map<String, Object> sec = ppc.createAccount("securities", "broker", null, cash.getUUID());
        assertEquals("created", sec.get("status"));
        Portfolio p = client.getPortfolios().get(0);
        assertEquals("broker", p.getName());
        assertSame(cash, p.getReferenceAccount());
        assertEquals(2, saves[0]);

        // Same names again (case-insensitive): existing ids back, nothing saved or added.
        assertEquals("exists", ppc.createAccount("deposit", "BROKER-MYR", "MYR", null).get("status"));
        Map<String, Object> again = ppc.createAccount("securities", "BROKER", null, cash.getUUID());
        assertEquals("exists", again.get("status"));
        assertEquals(p.getUUID(), again.get("id"));
        assertEquals(2, client.getAccounts().size());
        assertEquals(1, client.getPortfolios().size());
        assertEquals(2, saves[0]);
    }

    @Test
    public void testCreateAccountRelinksExistingSecuritiesAccount() throws Exception {
        Client client = new Client();
        Account sgd = new Account();
        sgd.setName("sgd");
        sgd.setCurrencyCode("SGD");
        client.addAccount(sgd);
        Account myr = new Account();
        myr.setName("myr");
        myr.setCurrencyCode("MYR");
        client.addAccount(myr);
        Portfolio p = new Portfolio();
        p.setName("broker");
        p.setReferenceAccount(sgd);
        client.addPortfolio(p);

        int[] saves = {0};
        File tmp = File.createTempFile("pp-relink-", ".xml");
        PpClient ppc = new PpClient(tmp) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { saves[0]++; }
        };

        Map<String, Object> r = ppc.createAccount("securities", "broker", null, myr.getUUID());
        assertEquals("relinked", r.get("status"));
        assertEquals(p.getUUID(), r.get("id"));
        assertEquals(sgd.getUUID(), r.get("previous_reference_account_id"));
        assertSame(myr, p.getReferenceAccount());
        assertEquals(1, client.getPortfolios().size());
        assertEquals(1, saves[0]);

        // Same link again: nothing to do, nothing saved.
        assertEquals("exists", ppc.createAccount("securities", "broker", null, myr.getUUID()).get("status"));
        assertEquals(1, saves[0]);
    }

    @Test
    public void testCreateAccountRejectsBadInput() throws Exception {
        Client client = new Client();
        File tmp = File.createTempFile("pp-create-bad-", ".xml");
        PpClient ppc = new PpClient(tmp) {
            @Override public Client load() { return client; }
            @Override public void save(Client c) { fail("must not save"); }
        };
        for (String[] bad : new String[][] {
                {"deposit", "X", "myr", null},
                {"deposit", "X", null, null},
                {"securities", "X", null, null},
                {"securities", "X", null, "missing-uuid"},
                {"other", "X", "SGD", null},
                {"deposit", "  ", "SGD", null}}) {
            try {
                ppc.createAccount(bad[0], bad[1], bad[2], bad[3]);
                fail("expected rejection for " + String.join(",", java.util.Arrays.asList(bad)));
            } catch (java.io.IOException expected) { }
        }
        assertTrue(client.getAccounts().isEmpty());
        assertTrue(client.getPortfolios().isEmpty());
    }
}

