package name.abuchen.portfolio.cli;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.function.Function;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;

import name.abuchen.portfolio.model.Account;
import name.abuchen.portfolio.model.AccountTransaction;
import name.abuchen.portfolio.model.BuySellEntry;
import name.abuchen.portfolio.model.Classification;
import name.abuchen.portfolio.model.Classification.Assignment;
import name.abuchen.portfolio.model.Client;
import name.abuchen.portfolio.model.ClientFactory;
import name.abuchen.portfolio.model.HeadlessSave;
import name.abuchen.portfolio.model.InvestmentVehicle;
import name.abuchen.portfolio.model.LatestSecurityPrice;
import name.abuchen.portfolio.model.SecurityPrice;
import name.abuchen.portfolio.model.Portfolio;
import name.abuchen.portfolio.model.PortfolioTransaction;
import name.abuchen.portfolio.model.Security;
import name.abuchen.portfolio.model.SecurityProperty;
import name.abuchen.portfolio.model.Taxonomy;
import name.abuchen.portfolio.online.QuoteFeed;
import name.abuchen.portfolio.online.QuoteFeedData;
import name.abuchen.portfolio.online.impl.EODHistoricalDataQuoteFeed;
import name.abuchen.portfolio.model.Transaction;
import name.abuchen.portfolio.money.CurrencyConverter;
import name.abuchen.portfolio.money.CurrencyConverterImpl;
import name.abuchen.portfolio.money.ExchangeRateProviderFactory;
import name.abuchen.portfolio.money.ExchangeRate;
import name.abuchen.portfolio.money.Money;
import name.abuchen.portfolio.money.Values;
import name.abuchen.portfolio.snapshot.AssetPosition;
import name.abuchen.portfolio.datatransfer.Extractor;
import name.abuchen.portfolio.datatransfer.Extractor.BuySellEntryItem;
import name.abuchen.portfolio.datatransfer.Extractor.SecurityItem;
import name.abuchen.portfolio.datatransfer.Extractor.TransactionItem;
import name.abuchen.portfolio.datatransfer.SecurityCache;
import name.abuchen.portfolio.datatransfer.ibflex.IBFlexStatementExtractor;
import name.abuchen.portfolio.snapshot.ClientSnapshot;
import name.abuchen.portfolio.snapshot.filter.ClientClassificationFilter;
import org.eclipse.core.runtime.NullProgressMonitor;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import javax.xml.transform.TransformerException;
import javax.xml.transform.TransformerFactory;
import javax.xml.transform.dom.DOMSource;
import javax.xml.transform.stream.StreamResult;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;
import org.xml.sax.SAXException;

public class PpClient {
    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();
    private final File clientFile;
    private final char[] password;

    public PpClient(File clientFile) {
        this.clientFile = clientFile;
        this.password = null;
    }

    public PpClient(File clientFile, char[] password) {
        this.clientFile = clientFile;
        this.password = password;
    }

    public Client load() throws IOException {
        if (!clientFile.exists()) {
            throw new IOException("PP file not found: " + clientFile.getAbsolutePath());
        }
        // Try up to 3 times with recovery
        for (int attempt = 0; attempt < 3; attempt++) {
            try {
                return ClientFactory.load(clientFile, password, new NullProgressMonitor());
            } catch (Exception e) {
                if (attempt < 2 && (e.getMessage() != null && (
                        e.getMessage().contains("Protocol message") ||
                        e.getMessage().contains("IllegalBlockSize") ||
                        e.getMessage().contains("decrypt")))) {
                    System.err.println("PP file corrupted, attempting recovery (attempt " + (attempt + 1) + ")...");
                    // Trigger external recovery
                    try {
                        ProcessBuilder pb = new ProcessBuilder("python3", "/app/src/onedrive_download.py");
                        pb.inheritIO();
                        Process p = pb.start();
                        p.waitFor();
                    } catch (Exception ignored) {}
                } else {
                    throw new IOException("Failed to load PP file: " + e.getMessage(), e);
                }
            }
        }
        throw new IOException("Failed to load PP file after 3 recovery attempts");
    }

    public void save(Client client) throws IOException {
        HeadlessSave.save(client, clientFile, password);
    }

    /**
     * Refresh every security's prices from its configured quote feed, mirroring
     * the desktop app's price update: MANUAL/null feeds and securities with a
     * permanent feed error are skipped, historical quotes honour the feed's
     * update policy, and the latest quote comes from the latest feed (the
     * security's feed when no separate latest feed is set). Saves only when a
     * price actually changed. Per-security failures are collected in errors[]
     * instead of aborting the sweep. Throwable is caught per security because
     * a broken provider class surfaces as an Error (for example a service
     * configuration error or a missing class), not an Exception.
     */
    public Map<String, Object> updatePrices() throws IOException {
        Client client = load();
        Map<String, Object> result = updatePricesOnClient(client, PpClient::quoteFeedProvider);
        if (Boolean.TRUE.equals(result.get("changed"))) {
            save(client);
        }
        @SuppressWarnings("unchecked")
        List<String> errors = (List<String>) result.get("errors");
        result.put("status", errors.isEmpty() ? "ok" : "partial");
        return result;
    }

    public Map<String, Object> updatePricesOnClient(
            Client client, Function<String, QuoteFeed> resolver) {
        int updated = 0;
        int skipped = 0;
        boolean changed = false;
        List<String> errors = new ArrayList<>();

        for (Security sec : client.getSecurities()) {
            String label = sec.getTickerSymbol() != null && !sec.getTickerSymbol().isEmpty()
                    ? sec.getTickerSymbol()
                    : sec.getName() != null ? sec.getName() : sec.getUUID();

            if (sec.getEphemeralData().hasPermanentError()) {
                skipped++;
                continue;
            }

            String histId = sec.getFeed();
            String latestId = sec.getLatestFeed() != null && !sec.getLatestFeed().isEmpty()
                    ? sec.getLatestFeed() : histId;
            boolean histUsable = usableFeedId(histId);
            boolean latestUsable = usableFeedId(latestId);
            if (!histUsable && !latestUsable) {
                skipped++;
                continue;
            }

            boolean secChanged = false;
            boolean attempted = false;
            boolean failed = false;
            QuoteFeed histFeed = null;

            if (histUsable) {
                try {
                    histFeed = resolver.apply(histId);
                } catch (Throwable e) {
                    errors.add(label + ": " + messageOf(e));
                    failed = true;
                }
                if (!failed && histFeed != null) {
                    attempted = true;
                    try {
                        QuoteFeedData data = histFeed.getHistoricalQuotes(sec, false);
                        List<Exception> dataErrors = data == null
                                ? List.of(new Exception("feed returned no data"))
                                : data.getErrors();
                        QuoteFeed.HistoricalUpdatePolicy policy =
                                histFeed.getHistoricalUpdatePolicy(sec);
                        if (policy == null) {
                            policy = QuoteFeed.HistoricalUpdatePolicy.MERGE;
                        }
                        Optional<String> identity =
                                histFeed.getHistoricalDataIdentity(sec);
                        if (identity == null) {
                            identity = Optional.empty();
                        }
                        Optional<String> stored = sec.getPropertyValue(SecurityProperty.Type.FEED,
                                QuoteFeed.HISTORICAL_DATA_IDENTITY);
                        boolean replace = policy == QuoteFeed.HistoricalUpdatePolicy.REPLACE
                                || (policy == QuoteFeed.HistoricalUpdatePolicy.REPLACE_IF_SOURCE_CHANGED
                                        && identity.isPresent() && !identity.get().isEmpty()
                                        && !identity.equals(stored));
                        if (data == null || data.getPrices().isEmpty()) {
                            // Nothing to apply; a partial feed must not clear prices.
                            for (Exception e : dataErrors) {
                                errors.add(label + ": " + messageOf(e));
                            }
                        } else if (replace) {
                            if (!dataErrors.isEmpty()) {
                                for (Exception e : dataErrors) {
                                    errors.add(label + ": " + messageOf(e));
                                }
                            } else {
                                // Compare before/after so a REPLACE feed serving
                                // identical prices does not re-save every sweep.
                                List<SecurityPrice> before = new ArrayList<>(sec.getPrices());
                                sec.removeAllPrices();
                                sec.addAllPrices(data.getPrices());
                                secChanged |= !before.equals(sec.getPrices());
                                if (identity.isPresent()) {
                                    secChanged |= sec.setPropertyValue(
                                            SecurityProperty.Type.FEED,
                                            QuoteFeed.HISTORICAL_DATA_IDENTITY, identity.get());
                                }
                            }
                        } else {
                            secChanged |= sec.addAllPrices(data.getPrices());
                            for (Exception e : dataErrors) {
                                errors.add(label + ": " + messageOf(e));
                            }
                        }
                    } catch (Throwable e) {
                        errors.add(label + ": " + messageOf(e));
                        failed = true;
                    }
                }
            }
            if (failed) {
                continue;
            }

            if (latestUsable) {
                QuoteFeed latestFeed = latestId.equals(histId) ? histFeed : null;
                if (latestFeed == null && !latestId.equals(histId)) {
                    try {
                        latestFeed = resolver.apply(latestId);
                    } catch (Throwable e) {
                        errors.add(label + ": " + messageOf(e));
                        latestFeed = null;
                    }
                }
                if (latestFeed != null) {
                    attempted = true;
                    try {
                        Security target = sec;
                        Optional<String> tickerOverride = sec.getPropertyValue(
                                SecurityProperty.Type.FEED, QuoteFeed.TICKER_SYMBOL_LATEST);
                        if (tickerOverride.isPresent() && !tickerOverride.get().isEmpty()) {
                            target = sec.deepCopy();
                            target.setTickerSymbol(tickerOverride.get());
                        }
                        Optional<LatestSecurityPrice> latest =
                                latestFeed.getLatestQuote(target);
                        if (latest.isPresent()) {
                            secChanged |= sec.setLatest(latest.get());
                        }
                    } catch (Throwable e) {
                        errors.add(label + ": " + messageOf(e));
                    }
                }
            }

            if (secChanged) {
                updated++;
                changed = true;
            } else if (!attempted) {
                skipped++;
            }
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("changed", changed);
        result.put("updated_securities", updated);
        result.put("skipped_securities", skipped);
        result.put("errors", errors);
        return result;
    }

    private static volatile Map<String, QuoteFeed> quoteFeedsById;
    private static volatile String quoteFeedLoadError;

    /**
     * Feed lookup that instantiates providers one by one instead of going
     * through PP's Factory: its ServiceLoader aborts the whole list when a
     * single provider class cannot load (the OAuth provider needs Eclipse
     * secure storage and can never authenticate headless anyway), which
     * would take down every working feed with it. Providers that fail to
     * instantiate are skipped and named in the error for their securities.
     */
    private static volatile HeadlessPpFeed headlessPpFeed;

    static QuoteFeed quoteFeedProvider(String feedId) {
        if (HeadlessPpFeed.feedId.equals(feedId)) {
            // PP's own provider needs Eclipse secure storage (OSGi) and can
            // never authenticate headless; the headless twin mirrors its
            // wire protocol with a file-backed refresh token instead.
            HeadlessPpFeed feed = headlessPpFeed;
            if (feed == null) {
                synchronized (PpClient.class) {
                    feed = headlessPpFeed;
                    if (feed == null) {
                        feed = new HeadlessPpFeed(
                                PpOauth.tokenFile(),
                                PpOauth.accountsBaseUrl,
                                HeadlessPpFeed.apiBaseUrl,
                                HttpClient.newHttpClient());
                        headlessPpFeed = feed;
                    }
                }
            }
            return feed;
        }
        Map<String, QuoteFeed> feeds = quoteFeedsById;
        if (feeds == null) {
            synchronized (PpClient.class) {
                feeds = quoteFeedsById;
                if (feeds == null) {
                    feeds = loadQuoteFeeds();
                    quoteFeedsById = feeds;
                }
            }
        }
        QuoteFeed feed = feeds.get(feedId);
        if (feed == null) {
            throw new IllegalStateException("no quote feed provider available for feed id "
                    + feedId
                    + (quoteFeedLoadError != null ? " (" + quoteFeedLoadError + ")" : ""));
        }
        return feed;
    }

    private static Map<String, QuoteFeed> loadQuoteFeeds() {
        Map<String, QuoteFeed> loaded = new LinkedHashMap<>();
        List<String> failed = new ArrayList<>();
        String servicePath = "/META-INF/services/" + QuoteFeed.class.getName();
        try (InputStream in = PpClient.class.getResourceAsStream(servicePath)) {
            if (in == null) {
                throw new IOException("quote feed service file not found: " + servicePath);
            }
            BufferedReader reader = new BufferedReader(
                    new InputStreamReader(in, StandardCharsets.UTF_8));
            for (String line = reader.readLine(); line != null; line = reader.readLine()) {
                int comment = line.indexOf('#');
                if (comment >= 0) {
                    line = line.substring(0, comment);
                }
                String providerClass = line.trim();
                if (providerClass.isEmpty()) {
                    continue;
                }
                try {
                    QuoteFeed feed = (QuoteFeed) Class.forName(providerClass)
                            .getDeclaredConstructor().newInstance();
                    applyApiKey(feed, System.getenv("EOD_API_KEY"));
                    loaded.put(feed.getId(), feed);
                } catch (Throwable e) {
                    failed.add(providerClass + ": " + messageOf(e));
                }
            }
        } catch (Throwable e) {
            failed.add(servicePath + ": " + messageOf(e));
        }
        if (!failed.isEmpty()) {
            quoteFeedLoadError = "unavailable providers: " + String.join("; ", failed);
        }
        return Collections.unmodifiableMap(loaded);
    }

    // the eod feed takes a key only through its setter (desktop wiring
    // reads it from preferences); headless, feed it from the environment.
    static void applyApiKey(QuoteFeed feed,
            String apiKey) {
        if (feed instanceof EODHistoricalDataQuoteFeed eodFeed) {
            String key = (apiKey == null || apiKey.isBlank()) ? null : apiKey.trim();
            eodFeed.setApiKey(key);
        }
    }

    private static boolean usableFeedId(String feedId) {
        return feedId != null && !feedId.isEmpty() && !QuoteFeed.MANUAL.equals(feedId);
    }

    private static String messageOf(Throwable e) {
        return e.getMessage() != null ? e.getMessage() : e.toString();
    }

    public List<Map<String, Object>> listAccounts() throws IOException {
        Client client = load();
        List<Map<String, Object>> result = new ArrayList<>();
        for (Account account : client.getAccounts()) {
            Map<String, Object> acct = new HashMap<>();
            acct.put("id", account.getUUID());
            acct.put("name", account.getName());
            acct.put("currency", account.getCurrencyCode());
            result.add(acct);
        }
        for (Portfolio portfolio : client.getPortfolios()) {
            Map<String, Object> port = new HashMap<>();
            port.put("id", portfolio.getUUID());
            port.put("name", portfolio.getName());
            port.put("currency", portfolio.getReferenceAccount() != null
                    ? portfolio.getReferenceAccount().getCurrencyCode() : "");
            port.put("type", "PORTFOLIO");
            result.add(port);
        }
        return result;
    }

    /**
     * Create a deposit (cash) account or a securities account (PP "portfolio").
     * A securities account is linked to an existing deposit account as its
     * reference account, which PP uses for the cash leg of its buys and sells.
     * Idempotent by name (trimmed, case-insensitive) within each kind: an
     * existing account of the same name is returned with status "exists" and
     * the file is not saved, so a retried call never makes a duplicate. The
     * one exception: an existing securities account whose reference account
     * differs from the one given is re-linked to it (status "relinked").
     */
    public Map<String, Object> createAccount(String type, String name, String currencyCode,
            String referenceAccountId) throws IOException {
        String trimmed = name == null ? "" : name.trim();
        if (trimmed.isEmpty()) throw new IOException("name is required");
        boolean deposit = "deposit".equals(type);
        if (!deposit && !"securities".equals(type)) {
            throw new IOException("type must be deposit or securities, got: " + type);
        }

        Client client = load();
        Map<String, Object> response = new LinkedHashMap<>();
        response.put("type", type);

        if (deposit) {
            if (currencyCode == null || !currencyCode.matches("[A-Z]{3}")) {
                throw new IOException("currency must be a 3-letter ISO code, got: " + currencyCode);
            }
            for (Account a : client.getAccounts()) {
                if (a.getName() != null && a.getName().trim().equalsIgnoreCase(trimmed)) {
                    response.put("status", "exists");
                    response.put("id", a.getUUID());
                    response.put("name", a.getName());
                    response.put("currency", a.getCurrencyCode());
                    return response;
                }
            }
            Account account = new Account(trimmed);
            account.setCurrencyCode(currencyCode);
            client.addAccount(account);
            save(client);
            response.put("status", "created");
            response.put("id", account.getUUID());
            response.put("name", account.getName());
            response.put("currency", currencyCode);
            return response;
        }

        if (referenceAccountId == null || referenceAccountId.isEmpty()) {
            throw new IOException("reference-account-id is required for a securities account");
        }
        Account reference = findAccount(client, referenceAccountId);
        for (Portfolio p : client.getPortfolios()) {
            if (p.getName() != null && p.getName().trim().equalsIgnoreCase(trimmed)) {
                Account previous = p.getReferenceAccount();
                boolean relink = previous != reference;
                if (relink) {
                    p.setReferenceAccount(reference);
                    save(client);
                    response.put("previous_reference_account_id",
                            previous != null ? previous.getUUID() : null);
                }
                response.put("status", relink ? "relinked" : "exists");
                response.put("id", p.getUUID());
                response.put("name", p.getName());
                response.put("reference_account_id", reference.getUUID());
                response.put("reference_account_name", reference.getName());
                return response;
            }
        }
        Portfolio portfolio = new Portfolio(trimmed);
        portfolio.setReferenceAccount(reference);
        client.addPortfolio(portfolio);
        save(client);
        response.put("status", "created");
        response.put("id", portfolio.getUUID());
        response.put("name", portfolio.getName());
        response.put("reference_account_id", reference.getUUID());
        response.put("reference_account_name", reference.getName());
        return response;
    }

    public List<Map<String, Object>> listSecurities() throws IOException {
        Client client = load();
        List<Map<String, Object>> result = new ArrayList<>();
        for (Security security : client.getSecurities()) {
            Map<String, Object> sec = new HashMap<>();
            sec.put("id", security.getUUID());
            sec.put("name", security.getName());
            sec.put("isin", security.getIsin());
            sec.put("ticker", security.getTickerSymbol());
            sec.put("currency", security.getCurrencyCode());
            result.add(sec);
        }
        return result;
    }

    public Map<String, Object> insertTransaction(String accountId, String securityId, String type,
            String dateStr, double shares, double price, String currencyCode,
            double fees, double taxes, String notes, String offsetAccountId, String portfolioId) throws IOException {
        return insertTransaction(accountId, securityId, type, dateStr, shares, price, currencyCode,
                fees, taxes, notes, offsetAccountId, portfolioId, false);
    }

    public Map<String, Object> insertTransaction(String accountId, String securityId, String type,
            String dateStr, double shares, double price, String currencyCode,
            double fees, double taxes, String notes, String offsetAccountId, String portfolioId,
            boolean provisional) throws IOException {

        Client client = load();
        LocalDateTime dateTime = LocalDate.parse(dateStr).atStartOfDay();
        Account account = findAccount(client, accountId);
        Security security = securityId != null && !securityId.isEmpty()
                ? findSecurity(client, securityId) : null;

        String transactionId;

        if ("Buy".equals(type) || "Sell".equals(type)) {
            if (security == null) throw new IOException("Security required for " + type);

            BuySellEntry entry = new BuySellEntry();
            entry.setType("Buy".equals(type)
                    ? PortfolioTransaction.Type.BUY
                    : PortfolioTransaction.Type.SELL);
            entry.setDate(dateTime);
            entry.setSecurity(security);
            entry.setShares(Values.Share.factorize(shares));
            // PP semantics: the total is what moves through the cash account, so a
            // buy pays gross + fees + taxes and a sell receives gross - fees - taxes.
            // Fee/tax units are then carved out of it, leaving gross = price x shares.
            long grossCents = Math.round(price * Math.abs(shares) * 100);
            long costCents = Math.round(fees * 100) + Math.round(taxes * 100);
            entry.setMonetaryAmount(Money.of(currencyCode,
                    "Buy".equals(type) ? grossCents + costCents : grossCents - costCents));
            // Cash account: use offsetAccountId if it is an account UUID (findAccount succeeds)
            Account cashAccount = account;
            if (offsetAccountId != null && !offsetAccountId.isEmpty()
                    && !offsetAccountId.equals(accountId)) {
                try {
                    cashAccount = findAccount(client, offsetAccountId);
                } catch (IOException e) {
                    // offsetAccountId is not an account UUID (e.g., portfolio UUID from PP_OFFSET_MAP)
                    cashAccount = account;
                }
            }
            entry.setAccount(cashAccount);
            // Portfolio selection: portfolioId first, then accountId as refAccount
            Portfolio selected = null;
            if (portfolioId != null && !portfolioId.isEmpty()) {
                for (Portfolio p : client.getPortfolios()) {
                    if (p.getUUID().equals(portfolioId)) {
                        selected = p;
                        break;
                    }
                }
            }
            if (selected == null) {
                for (Portfolio p : client.getPortfolios()) {
                    if (p.getReferenceAccount() != null
                            && p.getReferenceAccount().getUUID().equals(accountId)) {
                        selected = p;
                        break;
                    }
                }
            }
            if (selected == null && !client.getPortfolios().isEmpty()) {
                selected = client.getPortfolios().get(0);
            }
            if (selected != null) {
                entry.setPortfolio(selected);
            }
            if (notes != null && !notes.isEmpty()) {
                entry.setNote(notes);
            }
            if (fees > 0) {
                entry.getPortfolioTransaction()
                        .addUnit(new Transaction.Unit(Transaction.Unit.Type.FEE,
                                Money.of(currencyCode, Math.round(fees * 100))));
            }
            if (taxes > 0) {
                entry.getPortfolioTransaction()
                        .addUnit(new Transaction.Unit(Transaction.Unit.Type.TAX,
                                Money.of(currencyCode, Math.round(taxes * 100))));
            }
            entry.insert();
            transactionId = entry.getPortfolioTransaction().getUUID();

        } else if ("Dividend".equals(type)) {
            if (security == null) throw new IOException("Security required for Dividend");
            AccountTransaction at = new AccountTransaction();
            at.setType(AccountTransaction.Type.DIVIDENDS);
            at.setDateTime(dateTime);
            at.setSecurity(security);
            at.setMonetaryAmount(Money.of(currencyCode, Math.round(price * 100)));
            at.setCurrencyCode(currencyCode);
            if (notes != null && !notes.isEmpty()) at.setNote(notes);
            if (fees > 0) at.addUnit(new Transaction.Unit(Transaction.Unit.Type.FEE,
                    Money.of(currencyCode, Math.round(fees * 100))));
            if (taxes > 0) at.addUnit(new Transaction.Unit(Transaction.Unit.Type.TAX,
                    Money.of(currencyCode, Math.round(taxes * 100))));
            account.addTransaction(at);
            transactionId = at.getUUID();

        } else if ("Deposit".equals(type)) {
            AccountTransaction at = new AccountTransaction();
            at.setType(AccountTransaction.Type.DEPOSIT);
            at.setDateTime(dateTime);
            at.setMonetaryAmount(Money.of(currencyCode, Math.round(price * 100)));
            at.setCurrencyCode(currencyCode);
            if (notes != null && !notes.isEmpty()) at.setNote(notes);
            account.addTransaction(at);
            transactionId = at.getUUID();

        } else if ("Withdrawal".equals(type)) {
            AccountTransaction at = new AccountTransaction();
            at.setType(AccountTransaction.Type.REMOVAL);
            at.setDateTime(dateTime);
            at.setMonetaryAmount(Money.of(currencyCode, Math.round(price * 100)));
            at.setCurrencyCode(currencyCode);
            if (notes != null && !notes.isEmpty()) at.setNote(notes);
            account.addTransaction(at);
            transactionId = at.getUUID();

        } else if ("Fee".equals(type)) {
            AccountTransaction at = new AccountTransaction();
            at.setType(AccountTransaction.Type.FEES);
            at.setDateTime(dateTime);
            at.setMonetaryAmount(Money.of(currencyCode, Math.round(fees * 100)));
            at.setCurrencyCode(currencyCode);
            if (notes != null && !notes.isEmpty()) at.setNote(notes);
            account.addTransaction(at);
            transactionId = at.getUUID();

        } else if ("Tax".equals(type)) {
            AccountTransaction at = new AccountTransaction();
            at.setType(AccountTransaction.Type.TAXES);
            at.setDateTime(dateTime);
            at.setMonetaryAmount(Money.of(currencyCode, Math.round(taxes * 100)));
            at.setCurrencyCode(currencyCode);
            if (notes != null && !notes.isEmpty()) at.setNote(notes);
            account.addTransaction(at);
            transactionId = at.getUUID();

        } else if ("Interest".equals(type) || "InterestCharge".equals(type)) {
            AccountTransaction at = new AccountTransaction();
            at.setType("Interest".equals(type)
                    ? AccountTransaction.Type.INTEREST : AccountTransaction.Type.INTEREST_CHARGE);
            at.setDateTime(dateTime);
            at.setMonetaryAmount(Money.of(currencyCode, Math.round(price * 100)));
            at.setCurrencyCode(currencyCode);
            if (notes != null && !notes.isEmpty()) at.setNote(notes);
            account.addTransaction(at);
            transactionId = at.getUUID();

        } else if ("DeliveryInbound".equals(type)) {
            if (security == null) throw new IOException("Security required for DeliveryInbound");
            if (portfolioId == null || portfolioId.isEmpty())
                throw new IOException("portfolio_id is required for DeliveryInbound");
            if (Values.Share.factorize(shares) <= 0)
                throw new IOException("Shares must factorize to a positive share count for DeliveryInbound");
            if (price < 0 || fees < 0 || taxes < 0)
                throw new IOException("DeliveryInbound price, fees and taxes must be non-negative");
            if (!currencyCode.equals(security.getCurrencyCode()))
                throw new IOException("Currency must match security currency for DeliveryInbound");
            if (!provisional && notes != null && notes.startsWith("[ESTIMATED]"))
                throw new IOException("Notes must not start with [ESTIMATED] unless provisional is set");
            PortfolioTransaction pt = new PortfolioTransaction(PortfolioTransaction.Type.DELIVERY_INBOUND);
            pt.setDateTime(dateTime);
            pt.setSecurity(security);
            pt.setShares(Values.Share.factorize(shares));
            // PP purchase semantics: gross = amount - fees - taxes = price x shares
            long amountCents = Math.round(price * shares * 100)
                    + Math.round(fees * 100) + Math.round(taxes * 100);
            pt.setMonetaryAmount(Money.of(security.getCurrencyCode(), amountCents));
            pt.setCurrencyCode(security.getCurrencyCode());
            String storedNotes = provisional
                    ? "[ESTIMATED] " + (notes != null ? notes : "") : notes;
            if (storedNotes != null && !storedNotes.isEmpty()) pt.setNote(storedNotes);
            if (fees > 0) {
                pt.addUnit(new Transaction.Unit(Transaction.Unit.Type.FEE,
                        Money.of(security.getCurrencyCode(), Math.round(fees * 100))));
            }
            if (taxes > 0) {
                pt.addUnit(new Transaction.Unit(Transaction.Unit.Type.TAX,
                        Money.of(security.getCurrencyCode(), Math.round(taxes * 100))));
            }
            // Explicit portfolio only: no PP_OFFSET_MAP, reference-account
            // match, or first-portfolio fallback for a delivery.
            Portfolio selected = findPortfolio(client, portfolioId);
            if (isPotentialDuplicateAgainst(pt, selected))
                throw new IOException("Duplicate delivery already recorded");
            selected.addTransaction(pt);
            transactionId = pt.getUUID();

        } else {
            throw new IOException("Unknown transaction type: " + type);
        }

        save(client);

        Map<String, Object> response = new HashMap<>();
        response.put("transaction_id", transactionId);
        response.put("status", "inserted");
        return response;
    }

    /** A portfolio transaction found by UUID, with the portfolio holding it. */
    private static final class FoundTransaction {
        final Portfolio portfolio;
        final PortfolioTransaction transaction;

        FoundTransaction(Portfolio portfolio, PortfolioTransaction transaction) {
            this.portfolio = portfolio;
            this.transaction = transaction;
        }
    }

    /** Find a portfolio transaction by UUID across all portfolios. */
    private FoundTransaction findPortfolioTransaction(Client client, String transactionId)
            throws IOException {
        for (Portfolio p : client.getPortfolios()) {
            for (PortfolioTransaction t : p.getTransactions()) {
                if (t.getUUID().equals(transactionId)) {
                    return new FoundTransaction(p, t);
                }
            }
        }
        throw new IOException("Transaction not found: " + transactionId);
    }

    /** Has this delivery already been reversed in this portfolio? */
    private boolean isReversed(Portfolio portfolio, String transactionId) {
        String prefix = "[REVERSAL of " + transactionId + "]";
        for (PortfolioTransaction t : portfolio.getTransactions()) {
            if (t.getType() == PortfolioTransaction.Type.DELIVERY_OUTBOUND
                    && t.getNote() != null && t.getNote().startsWith(prefix)) return true;
        }
        return false;
    }

    /** Is this outbound the reversal leg of a delivery inbound in this portfolio? */
    private boolean isReversalOf(PortfolioTransaction outbound, Portfolio portfolio) {
        String note = outbound.getNote();
        String prefix = "[REVERSAL of ";
        if (note == null || !note.startsWith(prefix)) return false;
        int end = note.indexOf(']', prefix.length());
        if (end < 0) return false;
        String uuid = note.substring(prefix.length(), end);
        for (PortfolioTransaction t : portfolio.getTransactions()) {
            if (t.getType() == PortfolioTransaction.Type.DELIVERY_INBOUND
                    && t.getUUID().equals(uuid)) return true;
        }
        return false;
    }

    /**
     * Update a provisional (estimated) DELIVERY_INBOUND in place.
     * A confirmed delivery can only be undone by reversal, never rewritten.
     * @param expectedShares nullable — null means "do not check shares"
     * @param notes nullable — null keeps the existing note
     * @param confirm the broker confirmed these values: drop the [ESTIMATED] marker
     */
    public Map<String, Object> updateDelivery(String transactionId, String expectedSecurityId,
            Double expectedShares, double shares, double price, double fees, double taxes,
            String notes, boolean confirm) throws IOException {
        Client client = load();
        FoundTransaction found = findPortfolioTransaction(client, transactionId);
        Portfolio portfolio = found.portfolio;
        PortfolioTransaction pt = found.transaction;

        if (pt.getType() != PortfolioTransaction.Type.DELIVERY_INBOUND)
            throw new IOException("Only a DELIVERY_INBOUND can be updated");
        if (pt.getNote() == null || !pt.getNote().startsWith("[ESTIMATED]"))
            throw new IOException("Only a provisional (estimated) delivery can be updated"
                    + " — reverse and re-insert a confirmed one");
        if (isReversed(portfolio, transactionId))
            throw new IOException("Delivery " + transactionId + " has already been reversed");
        if (pt.getSecurity() == null || !pt.getSecurity().getUUID().equals(expectedSecurityId))
            throw new IOException("Security mismatch: expected " + expectedSecurityId);
        if (expectedShares != null && Values.Share.factorize(expectedShares) != pt.getShares())
            throw new IOException("Shares mismatch");
        if (Values.Share.factorize(shares) <= 0)
            throw new IOException("Shares must factorize to a positive share count for DeliveryInbound");
        if (price < 0 || fees < 0 || taxes < 0)
            throw new IOException("DeliveryInbound price, fees and taxes must be non-negative");

        // Duplicate check on the candidate values, excluding the updated UUID
        long amountCents = Math.round(price * shares * 100)
                + Math.round(fees * 100) + Math.round(taxes * 100);
        PortfolioTransaction candidate =
                new PortfolioTransaction(PortfolioTransaction.Type.DELIVERY_INBOUND);
        candidate.setDateTime(pt.getDateTime());
        candidate.setSecurity(pt.getSecurity());
        candidate.setShares(Values.Share.factorize(shares));
        candidate.setMonetaryAmount(Money.of(pt.getCurrencyCode(), amountCents));
        candidate.setCurrencyCode(pt.getCurrencyCode());
        if (isPotentialDuplicateAgainst(candidate, portfolio, transactionId))
            throw new IOException("Update would duplicate an existing delivery");

        pt.setShares(Values.Share.factorize(shares));
        pt.setMonetaryAmount(Money.of(pt.getCurrencyCode(), amountCents));
        pt.removeUnits(Transaction.Unit.Type.FEE);
        pt.removeUnits(Transaction.Unit.Type.TAX);
        if (fees > 0) {
            pt.addUnit(new Transaction.Unit(Transaction.Unit.Type.FEE,
                    Money.of(pt.getCurrencyCode(), Math.round(fees * 100))));
        }
        if (taxes > 0) {
            pt.addUnit(new Transaction.Unit(Transaction.Unit.Type.TAX,
                    Money.of(pt.getCurrencyCode(), Math.round(taxes * 100))));
        }
        String base = notes != null ? notes : (pt.getNote() != null ? pt.getNote() : "");
        if (base.startsWith("[ESTIMATED]")) {
            base = base.substring("[ESTIMATED]".length());
            if (base.startsWith(" ")) base = base.substring(1);
        }
        pt.setNote(confirm ? base : "[ESTIMATED] " + base);

        save(client);

        Map<String, Object> response = new HashMap<>();
        response.put("transaction_id", transactionId);
        response.put("portfolio_id", portfolio.getUUID());
        response.put("security_id", pt.getSecurity().getUUID());
        response.put("account_id", portfolio.getReferenceAccount() != null
                ? portfolio.getReferenceAccount().getUUID() : "");
        response.put("date", pt.getDateTime().toLocalDate().toString());
        response.put("shares", pt.getShares());
        response.put("amount_cents", pt.getAmount());
        response.put("notes", pt.getNote());
        response.put("status", "updated");
        return response;
    }

    /**
     * Reverse a DELIVERY_INBOUND with a DELIVERY_OUTBOUND leg in the same
     * portfolio. The original delivery is left untouched — both legs stay
     * visible as the audit trail. Works for confirmed deliveries too.
     * @param expectedShares nullable — null means "do not check shares"
     */
    public Map<String, Object> reverseDelivery(String transactionId, String expectedSecurityId,
            Double expectedShares, String notes) throws IOException {
        Client client = load();
        FoundTransaction found = findPortfolioTransaction(client, transactionId);
        Portfolio portfolio = found.portfolio;
        PortfolioTransaction pt = found.transaction;

        if (pt.getType() != PortfolioTransaction.Type.DELIVERY_INBOUND)
            throw new IOException("Only a DELIVERY_INBOUND can be reversed");
        if (isReversed(portfolio, transactionId))
            throw new IOException("Delivery " + transactionId + " has already been reversed");
        if (pt.getSecurity() == null || !pt.getSecurity().getUUID().equals(expectedSecurityId))
            throw new IOException("Security mismatch: expected " + expectedSecurityId);
        if (expectedShares != null && Values.Share.factorize(expectedShares) != pt.getShares())
            throw new IOException("Shares mismatch");

        PortfolioTransaction outbound =
                new PortfolioTransaction(PortfolioTransaction.Type.DELIVERY_OUTBOUND);
        outbound.setDateTime(pt.getDateTime());
        outbound.setSecurity(pt.getSecurity());
        outbound.setShares(pt.getShares());
        outbound.setMonetaryAmount(Money.of(pt.getCurrencyCode(), pt.getAmount()));
        outbound.setCurrencyCode(pt.getCurrencyCode());
        outbound.setNote("[REVERSAL of " + transactionId + "] " + (notes != null ? notes : ""));
        // The reversal matches the original on every duplicate field, so the
        // duplicate check must exclude the transaction being reversed.
        if (isPotentialDuplicateAgainst(outbound, portfolio, transactionId))
            throw new IOException("Duplicate delivery already recorded");
        portfolio.addTransaction(outbound);

        save(client);

        Map<String, Object> response = new HashMap<>();
        response.put("transaction_id", outbound.getUUID());
        response.put("reversed_transaction_id", transactionId);
        response.put("portfolio_id", portfolio.getUUID());
        response.put("security_id", pt.getSecurity().getUUID());
        response.put("status", "reversed");
        return response;
    }

    /**
     * Remove one cash item (dividend, tax, fee or interest) that was booked by
     * mistake. The date and amount must match the entry, so a wrong ID removes
     * nothing. Trades and transfers have a second leg and are refused. A
     * "refused" status means the file was not written.
     */
    public Map<String, Object> deleteCashItem(String transactionId, String expectedDate,
            double expectedAmount) throws IOException {
        Client client = load();
        for (Account account : client.getAccounts()) {
            for (AccountTransaction t : account.getTransactions()) {
                if (!t.getUUID().equals(transactionId)) continue;
                if (!BOOKED_CASH_TYPES.contains(t.getType()) || t.getCrossEntry() != null)
                    return refused("only a dividend, tax, fee or interest entry can be deleted, not " + t.getType());
                if (!t.getDateTime().toLocalDate().equals(LocalDate.parse(expectedDate)))
                    return refused("the entry is dated " + t.getDateTime().toLocalDate());
                if (t.getAmount() != Values.Amount.factorize(expectedAmount))
                    return refused("the entry amount is " + t.getAmount() / Values.Amount.divider());
                account.deleteTransaction(t, client);
                save(client);
                Map<String, Object> response = new HashMap<>();
                response.put("status", "deleted");
                response.put("transaction_id", transactionId);
                response.put("account_id", account.getUUID());
                response.put("type", t.getType().name());
                response.put("notes", t.getNote() != null ? t.getNote() : "");
                return response;
            }
        }
        return refused("no such entry: " + transactionId);
    }

    private static Map<String, Object> refused(String reason) {
        Map<String, Object> response = new HashMap<>();
        response.put("status", "refused");
        response.put("reason", reason);
        return response;
    }

    public Map<String, Object> updateBalance(String accountId, double amount,
            String currencyCode, String dateStr, String notes) throws IOException {

        Client client = load();
        LocalDateTime dateTime = LocalDate.parse(dateStr).atStartOfDay();
        Account account = findAccount(client, accountId);

        // Match PP official UI AccountSnapshot.create() formula:
        // iterate account transactions only, use isDebit() for sign
        long currentBalance = 0;
        for (AccountTransaction t : account.getTransactions()) {
            long amt = t.getMonetaryAmount().getAmount();
            if (t.getType().isDebit())
                currentBalance -= amt;
            else
                currentBalance += amt;
        }

        long targetCents = Math.round(amount * 100);
        long delta = targetCents - currentBalance;
        Map<String, Object> response = new HashMap<>();

        if (delta == 0) {
            response.put("status", "unchanged");
            response.put("current_balance", currentBalance / 100.0);
            response.put("target_amount", amount);
            response.put("delta", 0);
            return response;
        }

        AccountTransaction at = new AccountTransaction();
        at.setType(delta > 0 ? AccountTransaction.Type.DEPOSIT : AccountTransaction.Type.REMOVAL);
        at.setDateTime(dateTime);
        at.setMonetaryAmount(Money.of(currencyCode, Math.abs(delta)));
        at.setCurrencyCode(currencyCode);
        String fullNotes = (notes != null && !notes.isEmpty() ? notes + " | " : "")
                + "Delta: " + (delta > 0 ? "+" : "") + String.format("%.2f", delta / 100.0)
                + " (target S" + String.format("%.2f", amount) + ", was S" + String.format("%.2f", currentBalance / 100.0) + ")";
        at.setNote(fullNotes);
        account.addTransaction(at);

        save(client);

        response.put("status", "updated");
        response.put("transaction_id", at.getUUID());
        response.put("current_balance", currentBalance / 100.0);
        response.put("target_amount", amount);
        response.put("delta", delta / 100.0);
        return response;
    }

    public Map<String, Object> queryTaxonomies(List<String> names) throws IOException {
        Client client = load();

        // Build a map of security -> holdings info (shares, latest price, currency)
        Map<String, Map<String, Object>> securityHoldings = new HashMap<>();
        for (Security sec : client.getSecurities()) {
            long shares = 0;
            for (Portfolio portfolio : client.getPortfolios()) {
                for (PortfolioTransaction t : portfolio.getTransactions()) {
                    if (sec.equals(t.getSecurity())) {
                        switch (t.getType()) {
                            case BUY: case TRANSFER_IN: case DELIVERY_INBOUND:
                                shares += t.getShares(); break;
                            case SELL: case TRANSFER_OUT: case DELIVERY_OUTBOUND:
                                shares -= t.getShares(); break;
                            default: break;
                        }
                    }
                }
            }
            if (shares == 0) continue;

            // Always use the most recent price ≤ today from the full price history.
            // Never trust getLatest() directly — it can be years stale (stored separately).
            LatestSecurityPrice latest = null;
            LocalDate today = LocalDate.now();
            List<SecurityPrice> prices = sec.getPricesIncludingLatest();
            if (!prices.isEmpty()) {
                for (int i = prices.size() - 1; i >= 0; i--) {
                    SecurityPrice p = prices.get(i);
                    if (!p.getDate().isAfter(today)) {
                        if (p instanceof LatestSecurityPrice) {
                            latest = (LatestSecurityPrice) p;
                        } else {
                            latest = new LatestSecurityPrice(p.getDate(), p.getValue());
                        }
                        break;
                    }
                }
            }
            if (latest == null) continue;

            double price = latest.getValue() / Values.Quote.divider();
            double shareCount = Math.abs(shares) / Values.Share.divider();
            double marketValueNative = price * shareCount;

            // Find previous close price (strictly before latest date)
            Double pricePrevClose = null;
            Double priceChangePct = null;
            LocalDate latestDate = latest.getDate();
            for (int i = prices.size() - 1; i >= 0; i--) {
                SecurityPrice p = prices.get(i);
                if (p.getDate().isBefore(latestDate)) {
                    double prevPrice = p.getValue() / Values.Quote.divider();
                    if (prevPrice > 0) {
                        pricePrevClose = prevPrice;
                        priceChangePct = ((price - prevPrice) / prevPrice) * 100.0;
                    }
                    break;
                }
            }

            // Compute stale days
            long staleDays = java.time.temporal.ChronoUnit.DAYS.between(latestDate, today);

            Map<String, Object> h = new HashMap<>();
            h.put("currency", sec.getCurrencyCode());
            h.put("market_value_native", marketValueNative);
            h.put("name", sec.getName());
            h.put("ticker", sec.getTickerSymbol());
            h.put("shares_held", shares);
            h.put("latest_price_raw", latest.getValue());
            h.put("security_type", ""); // Not accessible via public API; use PP_DIVERSIFIED_TYPES env var
            h.put("price_prev_close", pricePrevClose);
            h.put("price_change_pct", priceChangePct != null ? Math.round(priceChangePct * 100.0) / 100.0 : null);
            h.put("stale_days", (int) staleDays);
            securityHoldings.put(sec.getUUID(), h);

        } // close for (Security sec : client.getSecurities())

        // Also build account balances for cash-equivalent accounts
        Map<String, Map<String, Object>> accountBalances = new HashMap<>();
        LocalDateTime now = LocalDateTime.now();
        for (Account account : client.getAccounts()) {
            long balance = account.getCurrentAmount(now);
            if (balance == 0) continue;
            Map<String, Object> h = new HashMap<>();
            h.put("currency", account.getCurrencyCode());
            h.put("market_value_native", balance / Values.Amount.divider());
            h.put("name", account.getName());
            accountBalances.put(account.getUUID(), h);
        }

        List<Map<String, Object>> taxonomies = new ArrayList<>();
        for (String name : names) {
            Taxonomy taxonomy = client.getTaxonomies().stream()
                    .filter(t -> name.equals(t.getId()) || name.equals(t.getName()))
                    .findFirst().orElse(null);
            if (taxonomy == null) continue;

            // We report direct children of root. For "Invested" (which has children),
            // we report its children instead (America, Developed ex-US, Emerging, Crypto).
            Map<String, Map<String, Object>> aggregated = new LinkedHashMap<>();
            Classification root = taxonomy.getRoot();
            for (Classification level1 : root.getChildren()) {
                if (level1.getChildren().isEmpty()) {
                    // Leaf at root level (e.g., Investable Cash)
                    aggregateAssignmentsFlat(level1, level1.getName(), securityHoldings, accountBalances, aggregated);
                } else {
                    // Has children — report at child level (e.g., America, etc.)
                    for (Classification level2 : level1.getChildren()) {
                        aggregateAssignmentsFlat(level2, level2.getName(), securityHoldings, accountBalances, aggregated);
                    }
                }
            }

            // Collect all assigned vehicle UUIDs for this taxonomy
            Set<String> assignedIds = new HashSet<>();
            collectAssignedIds(root, assignedIds);

            // Compute unclassified (Without Classification) residual
            double unclassifiedNative = 0;
            Map<String, Double> unclassifiedCurrencies = new LinkedHashMap<>();
            int unclassifiedCount = 0;
            List<Map<String, Object>> unclassifiedChildren = new ArrayList<>();
            for (Map.Entry<String, Map<String, Object>> e : securityHoldings.entrySet()) {
                if (!assignedIds.contains(e.getKey())) {
                    Map<String, Object> h = e.getValue();
                    double val = (Double) h.get("market_value_native");
                    unclassifiedNative += val;
                    unclassifiedCurrencies.merge((String) h.get("currency"), val, Double::sum);
                    unclassifiedCount++;
                    Map<String, Object> child = new HashMap<>();
                    child.put("name", h.get("name"));
                    child.put("ticker", h.getOrDefault("ticker", ""));
                    child.put("currency", h.get("currency"));
                    child.put("valuation_native", Math.round(val * 100.0) / 100.0);
                    child.put("security_uuid", e.getKey());
                    child.put("security_type", h.getOrDefault("security_type", ""));
                    child.put("price_prev_close", h.getOrDefault("price_prev_close", null));
                    child.put("price_change_pct", h.getOrDefault("price_change_pct", null));
                    child.put("stale_days", h.getOrDefault("stale_days", 0));
                    unclassifiedChildren.add(child);
                }
            }
            for (Map.Entry<String, Map<String, Object>> e : accountBalances.entrySet()) {
                if (!assignedIds.contains(e.getKey())) {
                    Map<String, Object> h = e.getValue();
                    double val = (Double) h.get("market_value_native");
                    unclassifiedNative += val;
                    unclassifiedCurrencies.merge((String) h.get("currency"), val, Double::sum);
                    unclassifiedCount++;
                    Map<String, Object> child = new HashMap<>();
                    child.put("name", h.getOrDefault("name", "Account " + e.getKey()));
                    child.put("ticker", "");
                    child.put("currency", h.get("currency"));
                    child.put("valuation_native", Math.round(val * 100.0) / 100.0);
                    child.put("security_uuid", e.getKey());
                    child.put("security_type", "Account");
                    child.put("price_prev_close", null);
                    child.put("price_change_pct", null);
                    child.put("stale_days", 0);
                    unclassifiedChildren.add(child);
                }
            }

            double grandNative = 0;
            for (Map<String, Object> agg : aggregated.values()) {
                grandNative += (Double) agg.get("total_native");
            }
            double fullTotal = grandNative + unclassifiedNative;

            List<Map<String, Object>> values = new ArrayList<>();
            for (Map.Entry<String, Map<String, Object>> entry : aggregated.entrySet()) {
                Map<String, Object> agg = entry.getValue();
                double nativeTotal = (Double) agg.get("total_native");
                Map<String, Object> v = new HashMap<>();
                v.put("value", entry.getKey());
                v.put("valuation_native", Math.round(nativeTotal * 100.0) / 100.0);
                v.put("currency", agg.get("currency"));
                v.put("count", agg.get("count"));
                v.put("currencies", agg.get("currencies"));
                v.put("children", agg.get("children"));
                v.put("share_pct", fullTotal > 0
                        ? Math.round(nativeTotal / fullTotal * 10000.0) / 100.0 : 0.0);
                values.add(v);
            }

            // Add Without Classification if there are unassigned holdings
            if (unclassifiedCount > 0) {
                Map<String, Object> wc = new HashMap<>();
                wc.put("value", "Without Classification");
                wc.put("valuation_native", Math.round(unclassifiedNative * 100.0) / 100.0);
                wc.put("currency", unclassifiedCurrencies.keySet().iterator().next());
                wc.put("count", unclassifiedCount);
                wc.put("currencies", unclassifiedCurrencies);
                wc.put("children", unclassifiedChildren);
                wc.put("share_pct", fullTotal > 0
                        ? Math.round(unclassifiedNative / fullTotal * 10000.0) / 100.0 : 0.0);
                values.add(wc);
            }

            Map<String, Object> tax = new HashMap<>();
            tax.put("name", name);
            tax.put("values", values);
            taxonomies.add(tax);
        }

        Map<String, Object> response = new HashMap<>();
        response.put("taxonomies", taxonomies);
        return response;
    }

    private void dumpTree(Classification cls, int depth) {
        String indent = "  ".repeat(depth);
        System.err.printf("%s[%s] %d assignments, %d children\n",
                indent, cls.getName(),
                cls.getAssignments().size(), cls.getChildren().size());
        for (Classification child : cls.getChildren()) {
            dumpTree(child, depth + 1);
        }
    }

    /** Recursively collect all assigned investment vehicle UUIDs in a taxonomy. */
    private void collectAssignedIds(Classification cls, Set<String> ids) {
        for (Assignment assignment : cls.getAssignments()) {
            ids.add(assignment.getInvestmentVehicle().getUUID());
        }
        for (Classification child : cls.getChildren()) {
            collectAssignedIds(child, ids);
        }
    }

    private void aggregateAssignmentsFlat(Classification cls, String groupName,
            Map<String, Map<String, Object>> securityHoldings,
            Map<String, Map<String, Object>> accountBalances,
            Map<String, Map<String, Object>> aggregated) {
        for (Assignment assignment : cls.getAssignments()) {
            addAssignmentToAggregate(assignment, groupName, securityHoldings, accountBalances, aggregated);
        }
        for (Classification child : cls.getChildren()) {
            aggregateAssignmentsFlat(child, groupName, securityHoldings, accountBalances, aggregated);
        }
    }

    private void addAssignmentToAggregate(Assignment assignment, String groupName,
            Map<String, Map<String, Object>> securityHoldings,
            Map<String, Map<String, Object>> accountBalances,
            Map<String, Map<String, Object>> aggregated) {
        String vehicleId = assignment.getInvestmentVehicle().getUUID();
        Map<String, Object> holding = securityHoldings.get(vehicleId);
        boolean isSecurity = holding != null;
        if (holding == null) {
            holding = accountBalances.get(vehicleId);
        }
        if (holding == null) return;
        String currency = (String) holding.get("currency");
        double nativeValue = (Double) holding.get("market_value_native");
        double weight = assignment.getWeight() / (double) Classification.ONE_HUNDRED_PERCENT;
        double prorated = nativeValue * weight;

        aggregated.computeIfAbsent(groupName, k -> {
            Map<String, Object> agg = new HashMap<>();
            agg.put("count", 0);
            agg.put("total_native", 0.0);
            agg.put("currencies", new LinkedHashMap<String, Double>());
            agg.put("children", new ArrayList<Map<String, Object>>());
            return agg;
        });
        Map<String, Object> agg = aggregated.get(groupName);
        agg.put("count", (Integer) agg.get("count") + 1);
        agg.put("total_native", (Double) agg.get("total_native") + prorated);
        @SuppressWarnings("unchecked")
        Map<String, Double> currencies = (Map<String, Double>) agg.get("currencies");
        currencies.merge(currency, prorated, Double::sum);
        agg.put("currency", currency);  // primary currency (may be overwritten)

        @SuppressWarnings("unchecked")
        List<Map<String, Object>> children = (List<Map<String, Object>>) agg.get("children");
        Map<String, Object> child = new HashMap<>();
        child.put("name", holding.get("name"));
        child.put("ticker", holding.getOrDefault("ticker", ""));
        child.put("currency", currency);
        child.put("valuation_native", Math.round(prorated * 100.0) / 100.0);
        child.put("security_uuid", vehicleId);
        child.put("security_type", holding.getOrDefault("security_type", ""));
        child.put("price_prev_close", holding.getOrDefault("price_prev_close", null));
        child.put("price_change_pct", holding.getOrDefault("price_change_pct", null));
        child.put("stale_days", holding.getOrDefault("stale_days", 0));
        children.add(child);
    }

    public Map<String, Object> dumpPortfolio() throws IOException {
        Client client = load();
        Map<String, Object> response = new HashMap<>();
        response.put("accounts", listAccounts());
        response.put("securities", listSecurities());

        List<Map<String, Object>> holdings = new ArrayList<>();
        for (Portfolio portfolio : client.getPortfolios()) {
            Map<String, Object> holding = new HashMap<>();
            holding.put("portfolio_id", portfolio.getUUID());
            holding.put("portfolio_name", portfolio.getName());
            holding.put("reference_account", portfolio.getReferenceAccount() != null
                    ? portfolio.getReferenceAccount().getUUID() : "");
            holdings.add(holding);
        }
        response.put("holdings", holdings);
        return response;
    }

    public Map<String, Object> getStatus() throws IOException {
        return getStatus(0);
    }

    /**
     * Status; with historyMonths > 0 also "history": native-currency values
     * of every portfolio and account at each of the last historyMonths
     * month-ends (the current month ends today), oldest first.
     */
    public Map<String, Object> getStatus(int historyMonths) throws IOException {
        Client client = load();
        Map<String, Object> result = new HashMap<>();

        List<Map<String, Object>> holdings = new ArrayList<>();
        double totalValue = 0;
        double equityValue = 0;
        Map<String, Double> currencyTotals = new LinkedHashMap<>();
        Map<String, Double> equityCurrencies = new LinkedHashMap<>();
        List<String> costWarnings = new ArrayList<>();
        List<Map<String,
                Object>> closedPositions = new ArrayList<>();
        Map<String,
                Map<String,
                Object>> costBasis =
                costBasis(client, closedPositions, costWarnings);

        for (Security security : client.getSecurities()) {
            Map<String, Object> h = new HashMap<>();
            h.put("security_id", security.getUUID());
            h.put("ticker", security.getTickerSymbol());
            h.put("name", security.getName());
            h.put("currency", security.getCurrencyCode());

            long shares = 0;
            Map<String, Long> sharesByPortfolio = new LinkedHashMap<>();
            for (Portfolio portfolio : client.getPortfolios()) {
                long portfolioShares = 0;
                for (PortfolioTransaction t : portfolio.getTransactions()) {
                    if (security.equals(t.getSecurity())) {
                        switch (t.getType()) {
                            case BUY:
                            case TRANSFER_IN:
                            case DELIVERY_INBOUND:
                                portfolioShares += t.getShares();
                                break;
                            case SELL:
                            case TRANSFER_OUT:
                            case DELIVERY_OUTBOUND:
                                portfolioShares -= t.getShares();
                                break;
                            default:
                                break;
                        }
                    }
                }
                shares += portfolioShares;
                if (portfolioShares != 0) {
                    sharesByPortfolio.merge(portfolio.getName(), portfolioShares, Long::sum);
                }
            }
            if (shares == 0) continue;

            LatestSecurityPrice latest = null;
            LocalDate today = LocalDate.now();
            List<SecurityPrice> prices = security.getPricesIncludingLatest();
            if (!prices.isEmpty()) {
                for (int i = prices.size() - 1; i >= 0; i--) {
                    SecurityPrice p = prices.get(i);
                    if (!p.getDate().isAfter(today)) {
                        if (p instanceof LatestSecurityPrice) {
                            latest = (LatestSecurityPrice) p;
                        } else {
                            latest = new LatestSecurityPrice(p.getDate(), p.getValue());
                        }
                        break;
                    }
                }
            }
            if (latest == null) continue;

            long quote = latest.getValue();
            long absShares = Math.abs(shares);
            double price = quote / Values.Quote.divider();
            double shareCount = absShares / Values.Share.divider();
            double marketValue = price * shareCount;
            h.put("latest_price", price);
            h.put("shares_display", shareCount);
            h.put("market_value", marketValue);
            h.put("price_date", latest.getDate().toString());
            List<Map<String, Object>> split = new ArrayList<>();
            for (Map.Entry<String, Long> e : sharesByPortfolio.entrySet()) {
                double portfolioShareCount = e.getValue() / Values.Share.divider();
                Map<String, Object> p = new HashMap<>();
                p.put("portfolio_name", e.getKey());
                p.put("shares", portfolioShareCount);
                p.put("market_value", price * portfolioShareCount);
                split.add(p);
            }
            h.put("by_portfolio", split);
            h.put("cost_basis", costBasis.get(security.getUUID()));

            totalValue += marketValue;
            equityValue += marketValue;
            String cc = security.getCurrencyCode();
            currencyTotals.merge(cc, marketValue, Double::sum);
            equityCurrencies.merge(cc, marketValue, Double::sum);

            holdings.add(h);
        }

        result.put("holdings", holdings);
        result.put("securities_with_holdings", holdings.size());
        result.put("total_securities", client.getSecurities().size());
        result.put("closed_positions", closedPositions);
        result.put("cost_basis_warnings", costWarnings);

        // Cash dividends actually credited this calendar year, per
        // currency (net amounts as recorded; partner repayments of a
        // shared bill are not dividends and stay out).
        int year = LocalDate.now().getYear();
        result.put("dividends_ytd_year", year);
        result.put("dividends_ytd", dividendsReceived(client, year));
        result.put("recent_dividends", recentDividends(client));

        // Last activity per portfolio/account, for data-freshness views.
        List<Map<String, Object>> portfolios = new ArrayList<>();
        for (Portfolio portfolio : client.getPortfolios()) {
            Map<String, Object> p = new HashMap<>();
            p.put("portfolio_id", portfolio.getUUID());
            p.put("name", portfolio.getName());
            p.put("last_transaction_date", lastDate(portfolio.getTransactions()));
            portfolios.add(p);
        }
        result.put("portfolios", portfolios);

        List<Map<String, Object>> accounts = new ArrayList<>();
        LocalDateTime now = LocalDateTime.now();
        for (Account account : client.getAccounts()) {
            long balance = account.getCurrentAmount(now);
            Map<String, Object> a = new HashMap<>();
            a.put("account_id", account.getUUID());
            a.put("name", account.getName());
            a.put("currency", account.getCurrencyCode());
            a.put("balance", balance / Values.Amount.divider());
            a.put("last_transaction_date", lastDate(account.getTransactions()));
            accounts.add(a);

            if (balance != 0) {
                double balDollars = balance / Values.Amount.divider();
                totalValue += balDollars;
                String cc = account.getCurrencyCode();
                currencyTotals.merge(cc, balDollars, Double::sum);
            }
        }
        result.put("accounts", accounts);

        Map<String, Object> summary = new HashMap<>();
        summary.put("total_value_approx", String.format("%.2f", totalValue));
        summary.put("equity_value_approx", String.format("%.2f", equityValue));
        summary.put("total_value_native", String.format("%.2f", totalValue));
        summary.put("equity_value_native", String.format("%.2f", equityValue));
        summary.put("currencies", currencyTotals);
        summary.put("equity_currencies", equityCurrencies);
        result.put("summary", summary);
        if (historyMonths > 0) {
            result.put("history", monthEndHistory(client, historyMonths));
        }

        return result;
    }

    /**
     * Money that crossed into (+) or out of (-) each account and portfolio in
     * (from, to]: deposits, removals, transfers, buys/sells between cash and
     * shares, and deliveries. Dividends, interest, fees and taxes are returns,
     * not flows. Summed over a group, moves between two of its members cancel,
     * so what is left is the money added from outside the group.
     */
    private static Map<String, Map<String, Map<String, Double>>> monthFlows(
            Client client, LocalDate from, LocalDate to) {
        Map<String, Map<String, Double>> accounts = new LinkedHashMap<>();
        for (Account account : client.getAccounts()) {
            for (AccountTransaction t : account.getTransactions()) {
                LocalDate d = t.getDateTime().toLocalDate();
                if (!d.isAfter(from) || d.isAfter(to)) continue;
                int sign;
                switch (t.getType()) {
                    case DEPOSIT:
                    case TRANSFER_IN:
                    case SELL:
                        sign = 1;
                        break;
                    case REMOVAL:
                    case TRANSFER_OUT:
                    case BUY:
                        sign = -1;
                        break;
                    default:
                        sign = 0;
                }
                if (sign == 0) continue;
                accounts.computeIfAbsent(account.getName(), k -> new LinkedHashMap<>())
                        .merge(t.getCurrencyCode(), sign * t.getAmount() / Values.Amount.divider(),
                                Double::sum);
            }
        }
        Map<String, Map<String, Double>> portfolios = new LinkedHashMap<>();
        for (Portfolio portfolio : client.getPortfolios()) {
            for (PortfolioTransaction t : portfolio.getTransactions()) {
                LocalDate d = t.getDateTime().toLocalDate();
                if (!d.isAfter(from) || d.isAfter(to)) continue;
                int sign;
                switch (t.getType()) {
                    case BUY:
                    case TRANSFER_IN:
                    case DELIVERY_INBOUND:
                        sign = 1;
                        break;
                    case SELL:
                    case TRANSFER_OUT:
                    case DELIVERY_OUTBOUND:
                        sign = -1;
                        break;
                    default:
                        sign = 0;
                }
                if (sign == 0) continue;
                portfolios.computeIfAbsent(portfolio.getName(), k -> new LinkedHashMap<>())
                        .merge(t.getCurrencyCode(), sign * t.getAmount() / Values.Amount.divider(),
                                Double::sum);
            }
        }
        Map<String, Map<String, Map<String, Double>>> flows = new LinkedHashMap<>();
        flows.put("accounts", accounts);
        flows.put("portfolios", portfolios);
        return flows;
    }

    /** Price of a security on or before a date, or null when none is known. */
    private static Long priceOnOrBefore(Security security, LocalDate date) {
        SecurityPrice best = null;
        for (SecurityPrice p : security.getPricesIncludingLatest()) {
            if (p.getDate().isAfter(date)) continue;
            if (best == null || p.getDate().isAfter(best.getDate())) best = p;
        }
        return best == null ? null : best.getValue();
    }

    private static List<Map<String, Object>> monthEndHistory(Client client, int months) {
        LocalDate today = LocalDate.now();
        List<LocalDate> ends = new ArrayList<>();
        LocalDate end = today;
        for (int i = 0; i < months; i++) {
            ends.add(0, end);
            end = end.withDayOfMonth(1).minusDays(1);
        }
        List<Map<String, Object>> history = new ArrayList<>();
        for (LocalDate date : ends) {
            Map<String, Map<String, Double>> portfolios = new LinkedHashMap<>();
            for (Portfolio portfolio : client.getPortfolios()) {
                Map<Security, Long> shares = new HashMap<>();
                for (PortfolioTransaction t : portfolio.getTransactions()) {
                    if (t.getSecurity() == null
                            || t.getDateTime().toLocalDate().isAfter(date)) continue;
                    long sign;
                    switch (t.getType()) {
                        case BUY:
                        case TRANSFER_IN:
                        case DELIVERY_INBOUND:
                            sign = 1;
                            break;
                        case SELL:
                        case TRANSFER_OUT:
                        case DELIVERY_OUTBOUND:
                            sign = -1;
                            break;
                        default:
                            sign = 0;
                    }
                    if (sign != 0) shares.merge(t.getSecurity(), sign * t.getShares(), Long::sum);
                }
                Map<String, Double> byCurrency = new LinkedHashMap<>();
                for (Map.Entry<Security, Long> e : shares.entrySet()) {
                    if (e.getValue() == 0) continue;
                    Long quote = priceOnOrBefore(e.getKey(), date);
                    if (quote == null) continue;
                    double value = (quote / Values.Quote.divider())
                            * (e.getValue() / Values.Share.divider());
                    byCurrency.merge(e.getKey().getCurrencyCode(), value, Double::sum);
                }
                if (!byCurrency.isEmpty()) portfolios.put(portfolio.getName(), byCurrency);
            }
            Map<String, Map<String, Double>> accounts = new LinkedHashMap<>();
            for (Account account : client.getAccounts()) {
                long balance = account.getCurrentAmount(date.atTime(23, 59, 59));
                if (balance == 0) continue;
                Map<String, Double> v = new LinkedHashMap<>();
                v.put(account.getCurrencyCode(), balance / Values.Amount.divider());
                accounts.put(account.getName(), v);
            }
            Map<String, Object> point = new LinkedHashMap<>();
            point.put("date", date.toString());
            point.put("portfolios", portfolios);
            point.put("accounts", accounts);
            point.put("flows", monthFlows(client, date.withDayOfMonth(1).minusDays(1), date));
            history.add(point);
        }
        return history;
    }

    /** Dividend cash credited in {@code year}, summed per currency. */
    static Map<String, Double> dividendsReceived(Client client, int year) {
        Map<String, Double> sums = new LinkedHashMap<>();
        for (Account account : client.getAccounts()) {
            for (AccountTransaction t : account.getTransactions()) {
                if (t.getType() != AccountTransaction.Type.DIVIDENDS) continue;
                if (t.getDateTime().toLocalDate().getYear() != year) continue;
                double amount = t.getMonetaryAmount().getAmount() / Values.Amount.divider();
                sums.merge(t.getCurrencyCode(), amount, Double::sum);
            }
        }
        return sums;
    }

    /**
     * Dividend account transactions in the last 90 days, oldest first, so
     * networth can tell a tracked dividend from one paid but not yet
     * recorded. Amounts are major units in the transaction currency.
     */
    static List<Map<String, Object>> recentDividends(Client client) {
        LocalDate today = LocalDate.now();
        LocalDate from = today.minusDays(90);
        List<Map<String, Object>> out = new ArrayList<>();
        for (Account account : client.getAccounts()) {
            for (AccountTransaction t : account.getTransactions()) {
                if (t.getType() != AccountTransaction.Type.DIVIDENDS) continue;
                LocalDate day = t.getDateTime().toLocalDate();
                if (day.isBefore(from) || day.isAfter(today)) continue;
                Map<String, Object> row = new HashMap<>();
                row.put("date", day.toString());
                row.put("ticker", t.getSecurity() == null ? null : t.getSecurity().getTickerSymbol());
                row.put("amount", t.getMonetaryAmount().getAmount() / Values.Amount.divider());
                row.put("currency", t.getCurrencyCode());
                out.add(row);
            }
        }
        out.sort(java.util.Comparator.comparing(row -> (String) row.get("date")));
        return out;
    }

    /** Note marks an option premium booked as a dividend ("XXX 100 P | ..."). */
    private static boolean isPremium(String note) {
        String n = note == null ? "" : note.toLowerCase();
        return n.contains("put") || n.contains("call") || n.contains("option")
                || n.contains("premium") || n.contains(" p |") || n.contains(" c |");
    }

    /**
     * Amount of t in the security's currency: its own amount when the
     * currencies match, else scaled by the gross-value forex unit. Null (and
     * a warning) when there is no rate to convert with.
     */
    private static Double inSecurityCurrency(Transaction t, Security sec, List<String> warnings) {
        double amount = t.getAmount() / Values.Amount.divider();
        String ccy = sec.getCurrencyCode();
        if (ccy == null || ccy.equals(t.getCurrencyCode())) return amount;
        Optional<Transaction.Unit> gross = t.getUnit(Transaction.Unit.Type.GROSS_VALUE);
        if (gross.isPresent() && gross.get().getForex() != null
                && ccy.equals(gross.get().getForex().getCurrencyCode())
                && gross.get().getAmount().getAmount() != 0) {
            return amount * gross.get().getForex().getAmount() / gross.get().getAmount().getAmount();
        }
        warnings.add(sec.getName() + " " + t.getDateTime().toLocalDate() + ": "
                + t.getCurrencyCode() + " to " + ccy + " has no exchange rate, left out");
        return null;
    }

    private static double round(double v, int places) {
        double f = Math.pow(10, places);
        return Math.round(v * f) / f;
    }

    /**
     * Cost basis per security, in the security's own currency (the logic of
     * the former tracker sheet):
     * avg_cost — moving average of the shares held, fees included; sales
     * don't change it. effective_cost — (buys incl. fees - sales - dividends
     * - option premiums + taxes/fees) / shares held; below 0 means all cash
     * is already out. Transfers between portfolios don't count.
     * Securities sold out land in `closed` with realized = -(net cash).
     */
    static Map<String,
            Map<String,
            Object>> costBasis(Client client,
            List<Map<String,
            Object>> closed, List<String> warnings) {
        Map<Security, List<Transaction>> bySec = new LinkedHashMap<>();
        for (Portfolio p : client.getPortfolios())
            for (PortfolioTransaction t : p.getTransactions())
                if (t.getSecurity() != null)
                    bySec.computeIfAbsent(t.getSecurity(), k -> new ArrayList<>()).add(t);
        for (Account a : client.getAccounts())
            for (AccountTransaction t : a.getTransactions())
                if (t.getSecurity() != null)
                    bySec.computeIfAbsent(t.getSecurity(), k -> new ArrayList<>()).add(t);

        Map<String, Map<String, Object>> out = new HashMap<>();
        for (Map.Entry<Security, List<Transaction>> e : bySec.entrySet()) {
            Security sec = e.getKey();
            List<Transaction> txs = e.getValue();
            // Date order; on the same day buys come before everything else.
            txs.sort((x, y) -> {
                int c = x.getDateTime().toLocalDate().compareTo(y.getDateTime().toLocalDate());
                return c != 0 ? c : Boolean.compare(!isAcquisition(x), !isAcquisition(y));
            });
            double shares = 0, cost = 0, buys = 0, sells = 0, div = 0, prem = 0, tax = 0;
            String first = null, run = null;
            boolean any = false;
            for (Transaction t : txs) {
                String date = t.getDateTime().toLocalDate().toString();
                if (t instanceof PortfolioTransaction) {
                    PortfolioTransaction pt = (PortfolioTransaction) t;
                    double q = pt.getShares() / Values.Share.divider();
                    switch (pt.getType()) {
                        case BUY:
                        case DELIVERY_INBOUND: {
                            Double amt = inSecurityCurrency(t, sec, warnings);
                            any = true;
                            if (first == null) first = date;
                            if (shares <= 1e-6) run = date;
                            if (amt != null) { buys += amt; cost += amt; }
                            shares += q;
                            break;
                        }
                        case SELL:
                        case DELIVERY_OUTBOUND: {
                            any = true;
                            if (pt.getType() == PortfolioTransaction.Type.SELL) {
                                Double amt = inSecurityCurrency(t, sec, warnings);
                                if (amt != null) sells += amt;
                            }
                            if (q > shares + 1e-6)
                                warnings.add(sec.getName() + ": sold more than held on " + date);
                            if (shares > 1e-9) {
                                double left = Math.max(shares - q, 0);
                                cost *= left / shares;
                                shares = left;
                            }
                            break;
                        }
                        default:
                            break; // transfers between portfolios
                    }
                } else {
                    AccountTransaction at = (AccountTransaction) t;
                    AccountTransaction.Type ty = at.getType();
                    if (ty != AccountTransaction.Type.DIVIDENDS && ty != AccountTransaction.Type.TAXES
                            && ty != AccountTransaction.Type.TAX_REFUND && ty != AccountTransaction.Type.FEES
                            && ty != AccountTransaction.Type.FEES_REFUND)
                        continue; // buy/sell cash legs: the portfolio side counts
                    Double amt = inSecurityCurrency(t, sec, warnings);
                    if (amt == null) continue;
                    any = true;
                    if (ty == AccountTransaction.Type.DIVIDENDS) {
                        if (isPremium(at.getNote())) prem += amt; else div += amt;
                    } else if (ty == AccountTransaction.Type.TAXES || ty == AccountTransaction.Type.FEES) {
                        tax += amt;
                    } else {
                        tax -= amt;
                    }
                }
            }
            if (!any) continue;
            double net = buys - sells - div - prem + tax;
            if (shares <= 1e-9) {
                Map<String, Object> c = new HashMap<>();
                c.put("name", sec.getName());
                c.put("ticker", sec.getTickerSymbol());
                c.put("currency", sec.getCurrencyCode());
                c.put("realized", round(-net, 2));
                c.put("first_buy", first);
                closed.add(c);
                continue;
            }
            Map<String, Object> cb = new HashMap<>();
            cb.put("avg_cost", round(cost / shares, 4));
            cb.put("effective_cost", round(net / shares, 4));
            cb.put("net_cash", round(net, 2));
            cb.put("dividends", round(div, 2));
            cb.put("premiums", round(prem, 2));
            cb.put("first_buy", first);
            cb.put("run_start", run);
            out.put(sec.getUUID(), cb);
        }
        return out;
    }

    private static boolean isAcquisition(Transaction t) {
        if (!(t instanceof PortfolioTransaction)) return false;
        PortfolioTransaction.Type ty = ((PortfolioTransaction) t).getType();
        return ty == PortfolioTransaction.Type.BUY || ty == PortfolioTransaction.Type.DELIVERY_INBOUND;
    }

    /** ISO date of the newest transaction not after today, or null when there is none. */
    private static String lastDate(List<? extends Transaction> transactions) {
        LocalDate today = LocalDate.now();
        LocalDate last = null;
        for (Transaction t : transactions) {
            LocalDate d = t.getDateTime().toLocalDate();
            if (d.isAfter(today)) continue;
            if (last == null || d.isAfter(last)) last = d;
        }
        return last == null ? null : last.toString();
    }

    public Map<String, Object> querySecurity(String query) throws IOException {
        return querySecurity(query, null);
    }

    public Map<String, Object> querySecurity(String query, String accountId) throws IOException {
        Client client = load();
        String q = query.toLowerCase().trim();

        Security found = null;
        for (Security s : client.getSecurities()) {
            if (s.getUUID().equals(query)
                    || (s.getTickerSymbol() != null && s.getTickerSymbol().toLowerCase().equals(q))
                    || (s.getIsin() != null && s.getIsin().equalsIgnoreCase(query))
                    || s.getName().toLowerCase().contains(q)) {
                found = s;
                break;
            }
        }

        if (found == null) {
            Map<String, Object> err = new HashMap<>();
            err.put("error", "Security not found: " + query);
            return err;
        }

        Map<String, Object> result = new HashMap<>();
        result.put("security_id", found.getUUID());
        result.put("ticker", found.getTickerSymbol());
        result.put("name", found.getName());
        result.put("isin", found.getIsin());
        result.put("currency", found.getCurrencyCode());

        // Per-account breakdown
        List<Map<String, Object>> accountBreakdown = new ArrayList<>();
        long totalShares = 0;
        long totalCostCents = 0;
        long totalBoughtShares = 0;

        for (Portfolio portfolio : client.getPortfolios()) {
            if (accountId != null && !accountId.isEmpty() && !portfolio.getUUID().equals(accountId)) {
                continue;
            }

            long acctShares = 0;
            long acctCostCents = 0;
            long acctBoughtShares = 0;
            for (PortfolioTransaction t : portfolio.getTransactions()) {
                if (!found.equals(t.getSecurity())) continue;
                switch (t.getType()) {
                    case BUY:
                    case TRANSFER_IN:
                    case DELIVERY_INBOUND:
                        acctShares += t.getShares();
                        break;
                    case SELL:
                    case TRANSFER_OUT:
                    case DELIVERY_OUTBOUND:
                        acctShares -= t.getShares();
                        break;
                    default:
                        break;
                }
                if (t.getType() == PortfolioTransaction.Type.BUY
                        || t.getType() == PortfolioTransaction.Type.DELIVERY_INBOUND) {
                    acctCostCents += t.getMonetaryAmount().getAmount();
                    acctBoughtShares += t.getShares();
                } else if (t.getType() == PortfolioTransaction.Type.DELIVERY_OUTBOUND
                        && isReversalOf(t, portfolio)) {
                    // Only a reversal leg unwinds the cost its inbound added;
                    // a real outbound delivery never moves cost basis, like SELL.
                    acctCostCents -= t.getMonetaryAmount().getAmount();
                    acctBoughtShares -= t.getShares();
                }
            }
            totalShares += acctShares;
            totalCostCents += acctCostCents;
            totalBoughtShares += acctBoughtShares;

            Map<String, Object> entry = new HashMap<>();
            entry.put("account_id", portfolio.getUUID());
            entry.put("account_name", portfolio.getName());
            entry.put("shares_held", acctShares);
            entry.put("shares_held_display", Math.abs(acctShares) / Values.Share.divider());
            accountBreakdown.add(entry);
        }

        result.put("shares_held", totalShares);
        result.put("shares_held_display", Math.abs(totalShares) / Values.Share.divider());
        result.put("accounts", accountBreakdown);

        // Price info
        LatestSecurityPrice latest = null;
        LocalDate today = LocalDate.now();
        List<SecurityPrice> prices = found.getPricesIncludingLatest();
        if (!prices.isEmpty()) {
            for (int i = prices.size() - 1; i >= 0; i--) {
                SecurityPrice p = prices.get(i);
                if (!p.getDate().isAfter(today)) {
                    if (p instanceof LatestSecurityPrice) {
                        latest = (LatestSecurityPrice) p;
                    } else {
                        latest = new LatestSecurityPrice(p.getDate(), p.getValue());
                    }
                    break;
                }
            }
        }

        double costBasis = totalCostCents / 100.0;
        result.put("total_cost_basis", Math.round(costBasis * 100.0) / 100.0);
        if (totalBoughtShares > 0) {
            double avgCostPerShare = costBasis / (Math.abs(totalBoughtShares) / Values.Share.divider());
            result.put("avg_cost_per_share", Math.round(avgCostPerShare * 100.0) / 100.0);
        } else {
            result.put("avg_cost_per_share", 0.0);
        }

        if (latest != null) {
            long quote = latest.getValue();
            double price = quote / Values.Quote.divider();
            double shareCount = Math.abs(totalShares) / Values.Share.divider();
            double marketValue = price * shareCount;
            result.put("latest_price", String.format("%.2f", price));
            result.put("market_value", String.format("%.2f", marketValue));
            result.put("shares_held_display", shareCount);
        }

        return result;
    }

    public List<Map<String, Object>> dumpTransactions() throws IOException {
        Client client = load();
        List<Map<String, Object>> result = new ArrayList<>();

        for (Account account : client.getAccounts()) {
            for (AccountTransaction t : account.getTransactions()) {
                Map<String, Object> tx = new HashMap<>();
                tx.put("date", t.getDateTime().toLocalDate().toString());
                tx.put("amount", t.getMonetaryAmount().getAmount());
                tx.put("amount_cents", (int) t.getMonetaryAmount().getAmount());
                tx.put("currency", t.getCurrencyCode());
                tx.put("account_id", account.getUUID());
                tx.put("type", t.getType().name());
                tx.put("uuid", t.getUUID());
                if (t.getSecurity() != null) {
                    tx.put("security_id", t.getSecurity().getUUID());
                }
                tx.put("notes", t.getNote() != null ? t.getNote() : "");
                result.add(tx);
            }
        }

        for (Portfolio portfolio : client.getPortfolios()) {
            for (PortfolioTransaction t : portfolio.getTransactions()) {
                Map<String, Object> tx = new HashMap<>();
                tx.put("date", t.getDateTime().toLocalDate().toString());
                tx.put("amount", t.getMonetaryAmount().getAmount());
                tx.put("amount_cents", (int) t.getMonetaryAmount().getAmount());
                tx.put("currency", t.getCurrencyCode());
                tx.put("account_id", portfolio.getReferenceAccount() != null
                        ? portfolio.getReferenceAccount().getUUID() : "");
                tx.put("type", t.getType().name());
                tx.put("uuid", t.getUUID());
                if (t.getSecurity() != null) {
                    tx.put("security_id", t.getSecurity().getUUID());
                }
                tx.put("notes", t.getNote() != null ? t.getNote() : "");
                result.add(tx);
            }
        }

        return result;
    }

    private Account findAccount(Client client, String accountId) throws IOException {
        for (Account a : client.getAccounts()) {
            if (a.getUUID().equals(accountId)) return a;
        }
        throw new IOException("Account not found: " + accountId);
    }

    private Portfolio findPortfolio(Client client, String portfolioId) throws IOException {
        for (Portfolio p : client.getPortfolios()) {
            if (p.getUUID().equals(portfolioId)) return p;
        }
        throw new IOException("Portfolio not found: " + portfolioId);
    }

    private Security findSecurity(Client client, String securityId) throws IOException {
        for (Security s : client.getSecurities()) {
            if (s.getUUID().equals(securityId)) return s;
        }
        throw new IOException("Security not found: " + securityId);
    }

    private boolean isDuplicate(BuySellEntry entry, Account account) {
        AccountTransaction at = entry.getAccountTransaction();
        PortfolioTransaction pt = entry.getPortfolioTransaction();

        for (AccountTransaction t : account.getTransactions()) {
            if (isPotentialDuplicate(at, t)) return true;
        }
        if (entry.getPortfolio() != null) {
            for (PortfolioTransaction t : entry.getPortfolio().getTransactions()) {
                if (isPotentialDuplicate(pt, t)) return true;
            }
        }
        return false;
    }

    /**
     * Same logic as PP DetectDuplicatesAction.isPotentialDuplicate.
     */
    private boolean isPotentialDuplicate(Transaction subject, Transaction other) {
        if (!other.getDateTime().toLocalDate().equals(subject.getDateTime().toLocalDate()))
            return false;
        if (!other.getCurrencyCode().equals(subject.getCurrencyCode()))
            return false;
        if (other.getAmount() != subject.getAmount())
            return false;
        if (other.getShares() != subject.getShares())
            return false;
        if (!java.util.Objects.equals(other.getSecurity(), subject.getSecurity()))
            return false;
        return true;
    }

    /** Thin wrapper: is the delivery already in this portfolio? */
    private boolean isPotentialDuplicateAgainst(PortfolioTransaction subject, Portfolio portfolio) {
        return isPotentialDuplicateAgainst(subject, portfolio, null);
    }

    /** Same, ignoring the transaction with this UUID (update / reverse). */
    private boolean isPotentialDuplicateAgainst(PortfolioTransaction subject, Portfolio portfolio,
            String excludeUuid) {
        for (PortfolioTransaction t : portfolio.getTransactions()) {
            if (excludeUuid != null && excludeUuid.equals(t.getUUID())) continue;
            if (isPotentialDuplicate(subject, t)) return true;
        }
        return false;
    }

    /**
     * Cash items the Flex import books itself, because the extractor names no
     * account for them. Deposits and withdrawals stay out: the owner may already
     * have recorded the other side of the transfer.
     */
    private static final Set<AccountTransaction.Type> BOOKED_CASH_TYPES = EnumSet.of(
            AccountTransaction.Type.DIVIDENDS,
            AccountTransaction.Type.TAXES, AccountTransaction.Type.TAX_REFUND,
            AccountTransaction.Type.FEES, AccountTransaction.Type.FEES_REFUND,
            AccountTransaction.Type.INTEREST, AccountTransaction.Type.INTEREST_CHARGE);

    /**
     * GST on a buy or sell, which IBKR lists under SalesTaxes although the
     * trade's netCash, the amount booked for the trade, already holds it.
     * GST on a currency conversion is a separate charge and stays booked.
     */
    private static boolean isTaxInsideTrade(AccountTransaction item) {
        return (item.getType() == AccountTransaction.Type.TAXES
                    || item.getType() == AccountTransaction.Type.TAX_REFUND)
                && item.getNote() != null && item.getNote().matches("(?s).*Tax \\((Buy|Sell) .*");
    }

    /**
     * Add a cash item unless the account already holds it. The daily sync
     * re-reads several days, and one day can hold two identical tax lines, so
     * each recorded transaction accounts for only one item. Compares gross
     * values: a withholding tax that arrives later changes only the net.
     *
     * @return false when the item was already recorded
     */
    private static boolean bookOnce(AccountTransaction item, Account account, Set<AccountTransaction> matched) {
        for (AccountTransaction t : account.getTransactions()) {
            if (t.getType() == item.getType()
                    && t.getDateTime().toLocalDate().equals(item.getDateTime().toLocalDate())
                    && t.getGrossValueAmount() == item.getGrossValueAmount()
                    && java.util.Objects.equals(t.getSecurity(), item.getSecurity())
                    && matched.add(t)) return false;
        }
        account.addTransaction(item);
        matched.add(item);
        return true;
    }

    /**
     * The cash IBKR reports per currency beside the cash recorded here, both at
     * the end of the statement's last day. Empty when the Flex query does not
     * include the cash report section.
     */
    private static List<Map<String, Object>> cashChecks(File xmlFile, Account sgdAccount, Account usdAccount)
            throws IOException {
        List<Map<String, Object>> checks = new ArrayList<>();
        try {
            DocumentBuilderFactory dbf = DocumentBuilderFactory.newInstance();
            dbf.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            NodeList statements = dbf.newDocumentBuilder().parse(xmlFile).getElementsByTagName("FlexStatement");
            for (int i = 0; i < statements.getLength(); i++) {
                Element statement = (Element) statements.item(i);
                NodeList reports = statement.getElementsByTagName("CashReportCurrency");
                for (int j = 0; j < reports.getLength(); j++) {
                    Element report = (Element) reports.item(j);
                    String currency = report.getAttribute("currency");
                    Account account = "SGD".equals(currency) ? sgdAccount : "USD".equals(currency) ? usdAccount : null;
                    if (account == null || report.getAttribute("endingCash").isEmpty()) continue;
                    LocalDate day = LocalDate.parse(statement.getAttribute("toDate"),
                            java.time.format.DateTimeFormatter.BASIC_ISO_DATE);
                    Map<String, Object> check = new HashMap<>();
                    check.put("account_id", account.getUUID());
                    check.put("currency", currency);
                    check.put("date", day.toString());
                    check.put("broker", Math.round(Double.parseDouble(report.getAttribute("endingCash")) * 100) / 100.0);
                    check.put("recorded", account.getCurrentAmount(day.atTime(23, 59, 59)) / Values.Amount.divider());
                    checks.add(check);
                }
            }
            return checks;
        } catch (ParserConfigurationException | SAXException e) {
            throw new IOException("Cannot read IBKR XML: " + e.getMessage(), e);
        }
    }

    /**
     * Copy of the Flex XML without its option (assetCategory OPT) trades, which
     * are collected into {@code optionTrades}. Returns the original file when it
     * holds no option trades.
     */
    private static File withoutOptionTrades(File xmlFile, List<Element> optionTrades) throws IOException {
        try {
            DocumentBuilderFactory dbf = DocumentBuilderFactory.newInstance();
            dbf.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            Document doc = dbf.newDocumentBuilder().parse(xmlFile);
            NodeList trades = doc.getElementsByTagName("Trade");
            for (int i = trades.getLength() - 1; i >= 0; i--) {
                Element t = (Element) trades.item(i);
                if ("OPT".equals(t.getAttribute("assetCategory"))) {
                    optionTrades.add(0, t);
                    t.getParentNode().removeChild(t);
                }
            }
            if (optionTrades.isEmpty()) return xmlFile;
            File out = File.createTempFile("ibkr-stock-", ".xml");
            TransformerFactory.newInstance().newTransformer()
                    .transform(new DOMSource(doc), new StreamResult(out));
            return out;
        } catch (ParserConfigurationException | SAXException | TransformerException e) {
            throw new IOException("Cannot read IBKR XML: " + e.getMessage(), e);
        }
    }

    /**
     * Books one option trade on its underlying: a sale's net premium is a
     * dividend, a purchase's net cost a fee. Expiry and assignment legs carry no
     * cash (the assigned stock arrives as its own stock trade) and book nothing.
     *
     * @return true for a dividend, false for a fee, null when nothing was booked
     */
    private Boolean bookOptionTrade(Client client, Element trade, Account sgdAccount, Account usdAccount)
            throws IOException {
        String tradeId = trade.getAttribute("tradeID");
        String note = trade.getAttribute("description") + " | Trade-ID: " + tradeId;
        long cents = Math.round(Double.parseDouble(trade.getAttribute("netCash")) * 100);
        if (cents == 0) return null;

        String currency = trade.getAttribute("currency");
        Account account = "SGD".equals(currency) ? sgdAccount : "USD".equals(currency) ? usdAccount : null;
        if (account == null) throw new IOException("no account configured for " + currency);
        // The daily sync re-reads several days of trades: book each trade once.
        for (AccountTransaction t : account.getTransactions()) {
            if (t.getNote() != null && t.getNote().contains("Trade-ID: " + tradeId)) return null;
        }

        String isin = trade.getAttribute("underlyingSecurityID");
        String symbol = trade.getAttribute("underlyingSymbol");
        Security underlying = null;
        for (Security s : client.getSecurities()) {
            if (!isin.isEmpty() && isin.equals(s.getIsin())) { underlying = s; break; }
        }
        if (underlying == null) {
            for (Security s : client.getSecurities()) {
                if (symbol.equals(s.getTickerSymbol())) { underlying = s; break; }
            }
        }
        if (underlying == null) throw new IOException("underlying " + symbol + " not found in PP");

        AccountTransaction t = new AccountTransaction();
        t.setType(cents > 0 ? AccountTransaction.Type.DIVIDENDS : AccountTransaction.Type.FEES);
        t.setDateTime(LocalDate.parse(trade.getAttribute("tradeDate"),
                java.time.format.DateTimeFormatter.BASIC_ISO_DATE).atStartOfDay());
        t.setCurrencyCode(currency);
        t.setAmount(Math.abs(cents) * Values.Amount.factor() / 100);
        t.setSecurity(underlying);
        t.setNote(note);
        account.addTransaction(t);
        return cents > 0;
    }

    /**
     * Import IBKR Flex Query XML using the same IBFlexStatementExtractor
     * as the Portfolio Performance desktop UI.
     * Handles: trades, dividends, deposits, fees, interest, taxes,
     * corporate actions, sales tax, FX conversions.
     * Matches securities by CONID → ISIN → ticker + exchange suffix.
     * Auto-creates missing securities.
     *
     * @param sgdAccountId optional UUID of SGD deposit account for trade routing
     * @param usdAccountId optional UUID of USD deposit account for trade routing
     */
    public Map<String, Object> importIbkr(File xmlFile, String sgdAccountId, String usdAccountId, String portfolioId) throws IOException {
        Client client = load();

        if (!xmlFile.exists()) {
            throw new IOException("IBKR XML file not found: " + xmlFile.getAbsolutePath());
        }

        // Pre-resolve the configured accounts
        Account sgdAccount = (sgdAccountId != null && !sgdAccountId.isEmpty())
                ? findAccount(client, sgdAccountId) : null;
        Account usdAccount = (usdAccountId != null && !usdAccountId.isEmpty())
                ? findAccount(client, usdAccountId) : null;
        Portfolio portfolio = (portfolioId != null && !portfolioId.isEmpty())
                ? findPortfolio(client, portfolioId) : null;

        // Option trades never reach PP's extractor: they are booked on the
        // underlying below, the way the owner records them.
        List<Element> optionTrades = new ArrayList<>();
        File stockXml = withoutOptionTrades(xmlFile, optionTrades);

        IBFlexStatementExtractor extractor = new IBFlexStatementExtractor(client);
        Extractor.InputFile inputFile = new Extractor.InputFile(stockXml);

        List<Exception> errors = new ArrayList<>();
        List<Extractor.Item> items;
        try {
            items = extractor.extract(new SecurityCache(client), inputFile, errors);
        } finally {
            if (!stockXml.equals(xmlFile)) stockXml.delete();
        }

        // Post-process: pair dividend taxes with dividend transactions
        extractor.postProcessing(items);

        int tradesImported = 0;
        int dividendsImported = 0;
        int otherImported = 0;
        int securitiesCreated = 0;
        int itemsSkipped = 0;
        Set<AccountTransaction> matchedCash = Collections.newSetFromMap(new IdentityHashMap<>());

        for (Extractor.Item item : items) {
            try {
                if (item instanceof SecurityItem si) {
                    client.addSecurity(si.getSecurity());
                    securitiesCreated++;

                } else if (item instanceof BuySellEntryItem bei) {
                    BuySellEntry entry = (BuySellEntry) bei.getSubject();
                    Account account = bei.getAccountPrimary();
                    // Override with configured account if extractor couldn't match
                    if (account == null) {
                        String currency = entry.getAccountTransaction().getCurrencyCode();
                        if ("SGD".equals(currency)) account = sgdAccount;
                        else if ("USD".equals(currency)) account = usdAccount;
                    }
                    if (account == null) {
                        itemsSkipped++;
                    } else {
                        entry.setAccount(account);
                        // Use first portfolio as default (same pattern as insertTransaction)
                        entry.setPortfolio(portfolio != null ? portfolio :
                            (client.getPortfolios().isEmpty() ? null : client.getPortfolios().get(0)));
                        if (entry.getPortfolio() == null) {
                            itemsSkipped++;
                        } else if (isDuplicate(entry, account)) {
                            itemsSkipped++;
                        } else {
                            entry.insert();
                            tradesImported++;
                        }
                    }

                } else if (item instanceof TransactionItem ti) {
                    Transaction txn = (Transaction) ti.getSubject();
                    if (ti.getAccountPrimary() == null && txn instanceof AccountTransaction at
                            && BOOKED_CASH_TYPES.contains(at.getType())) {
                        String currency = at.getCurrencyCode();
                        Account account = "SGD".equals(currency) ? sgdAccount : "USD".equals(currency) ? usdAccount : null;
                        if (account == null) throw new IOException("no account configured for " + currency);
                        if (isTaxInsideTrade(at) || !bookOnce(at, account, matchedCash)) itemsSkipped++;
                        else if (at.getType() == AccountTransaction.Type.DIVIDENDS) dividendsImported++;
                        else otherImported++;
                    } else if (ti.getAccountPrimary() != null) {
                        if (txn instanceof AccountTransaction at) {
                            ti.getAccountPrimary().addTransaction(at);
                            if (at.getType() == AccountTransaction.Type.DIVIDENDS)
                                dividendsImported++;
                            else
                                otherImported++;
                        } else if (txn instanceof PortfolioTransaction pt) {
                            // Corporate actions (deliveries, splits)
                            if (ti.getPortfolioPrimary() != null)
                                ti.getPortfolioPrimary().addTransaction(pt);
                            otherImported++;
                        }
                    } else {
                        itemsSkipped++;
                    }
                } else {
                    itemsSkipped++;
                }
            } catch (Exception e) {
                errors.add(new IOException("Failed to insert item: " + e.getMessage(), e));
            }
        }

        for (Element trade : optionTrades) {
            try {
                Boolean dividend = bookOptionTrade(client, trade, sgdAccount, usdAccount);
                if (dividend == null) itemsSkipped++;
                else if (dividend) dividendsImported++;
                else otherImported++;
            } catch (Exception e) {
                errors.add(new IOException("Option trade " + trade.getAttribute("tradeID")
                        + ": " + e.getMessage(), e));
            }
        }

        save(client);

        List<Map<String, Object>> cashChecks = List.of();
        try {
            cashChecks = cashChecks(xmlFile, sgdAccount, usdAccount);
        } catch (IOException | RuntimeException e) {
            errors.add(new IOException("cannot compare the cash: " + e.getMessage(), e));
        }

        Map<String, Object> result = new HashMap<>();
        result.put("status", "ok");
        result.put("cash_checks", cashChecks);
        result.put("trades_imported", tradesImported);
        result.put("dividends_imported", dividendsImported);
        result.put("other_imported", otherImported);
        result.put("securities_created", securitiesCreated);
        result.put("items_skipped", itemsSkipped);
        result.put("errors", errors.stream().map(e -> e.getMessage()).toList());
        return result;
    }
}
