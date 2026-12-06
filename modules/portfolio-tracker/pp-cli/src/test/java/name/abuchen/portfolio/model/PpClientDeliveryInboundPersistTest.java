package name.abuchen.portfolio.model;

import name.abuchen.portfolio.cli.PpClient;

import static org.junit.Assert.*;

import java.io.File;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import org.junit.Test;

/**
 * Real save/reload round-trip for a zero-cost DELIVERY_INBOUND
 * (friday-persona #111) and for a non-zero provisional delivery plus its
 * update/reverse correction (friday-persona #115).
 *
 * Excluded from Surefire: the vendored PP model jar is signed while
 * HeadlessSave is unsigned, so a real save() under Surefire throws a
 * signer-mismatch SecurityException. Run against the shaded jar:
 *   mvn package -DskipTests
 *   java -cp target/pp-cli.jar:target/test-classes:junit.jar:hamcrest-core.jar \
 *     org.junit.runner.JUnitCore name.abuchen.portfolio.model.PpClientDeliveryInboundPersistTest
 * Runs in BOTH save formats unconditionally (M-a): plain XML and encrypted
 * with a synthetic password. Disposable fixture only; no production file.
 */
public class PpClientDeliveryInboundPersistTest {

    private static final char[] PASSWORD = "persist-test-111".toCharArray();

    private Client fixture(boolean encrypted) {
        Client client = new Client();
        client.setBaseCurrency("SGD");
        Account acct = new Account();
        acct.setName("Test");
        acct.setCurrencyCode("SGD");
        client.addAccount(acct);
        Security sec = new Security();
        sec.setName("Test");
        sec.setCurrencyCode("SGD");
        sec.addPrice(new SecurityPrice(LocalDate.now().minusDays(1), 100_00000000L));
        client.addSecurity(sec);
        Portfolio portfolio = new Portfolio();
        portfolio.setName("Target");
        portfolio.setReferenceAccount(acct);
        client.addPortfolio(portfolio);
        // buildPersister only builds a body when BINARY or XML is set; without
        // XML an encrypted save wraps a null body and NPEs. A file loaded from
        // disk carries these flags; a fresh fixture must set them explicitly.
        client.getSaveFlags().add(SaveFlag.XML);
        if (encrypted) {
            client.getSaveFlags().add(SaveFlag.ENCRYPTED);
        }
        return client;
    }

    private void roundTrip(boolean encrypted) throws Exception {
        // Suffix matters: ClientFactory sniffs the format, and an encrypted
        // payload in a ".xml" file fails validation as "Invalid XML Format"
        // (proven by the pre-implementation spike). Production files are
        // ".portfolio", which is what the encrypted variant uses here.
        File tmpFile = File.createTempFile("pp-delivery-persist-",
            encrypted ? ".portfolio" : ".xml");
        tmpFile.deleteOnExit();
        Client client = fixture(encrypted);
        String portfolioId = client.getPortfolios().get(0).getUUID();
        String securityId = client.getSecurities().get(0).getUUID();
        String accountId = client.getAccounts().get(0).getUUID();

        PpClient writer = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        writer.save(client);

        PpClient inserter = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Map<String, Object> result = inserter.insertTransaction(accountId, securityId,
            "DeliveryInbound", "2026-06-01", 0.12345678, 0, "SGD", 0, 0,
            "persist note", null, portfolioId);
        assertEquals("inserted", result.get("status"));

        PpClient reader = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Client reloaded = reader.load();
        assertEquals(1, reloaded.getPortfolios().get(0).getTransactions().size());
        PortfolioTransaction pt = reloaded.getPortfolios().get(0).getTransactions().get(0);
        assertEquals(PortfolioTransaction.Type.DELIVERY_INBOUND, pt.getType());
        assertEquals(12345678L, pt.getShares());
        assertEquals(0, pt.getAmount());
        assertEquals("SGD", pt.getCurrencyCode());
        assertEquals("persist note", pt.getNote());

        List<Map<String, Object>> rows = reader.dumpTransactions();
        boolean found = false;
        for (Map<String, Object> row : rows) {
            if ("DELIVERY_INBOUND".equals(row.get("type"))) {
                found = true;
                assertEquals(0, ((Number) row.get("amount")).longValue());
                assertEquals(securityId, row.get("security_id"));
                assertEquals("2026-06-01", row.get("date"));
            }
        }
        assertTrue("dumpTransactions should list the DELIVERY_INBOUND row", found);
    }

    @Test
    public void testDeliveryInboundPersistsAndReadsBackPlain() throws Exception {
        roundTrip(false);
    }

    @Test
    public void testDeliveryInboundPersistsAndReadsBackEncrypted() throws Exception {
        roundTrip(true);
    }

    // ---- Non-zero provisional delivery + correction (friday-persona #115) ----

    private void roundTripNonzeroProvisional(boolean encrypted) throws Exception {
        File tmpFile = File.createTempFile("pp-delivery-persist-115-",
            encrypted ? ".portfolio" : ".xml");
        tmpFile.deleteOnExit();
        Client client = fixture(encrypted);
        String portfolioId = client.getPortfolios().get(0).getUUID();
        String securityId = client.getSecurities().get(0).getUUID();
        String accountId = client.getAccounts().get(0).getUUID();

        PpClient writer = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        writer.save(client);

        PpClient inserter = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Map<String, Object> result = inserter.insertTransaction(accountId, securityId,
            "DeliveryInbound", "2026-06-01", 10, 2.50, "SGD", 1.00, 0,
            "broker ref 123", null, portfolioId, true);
        assertEquals("inserted", result.get("status"));

        PpClient reader = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Client reloaded = reader.load();
        assertEquals(1, reloaded.getPortfolios().get(0).getTransactions().size());
        PortfolioTransaction pt = reloaded.getPortfolios().get(0).getTransactions().get(0);
        assertEquals(PortfolioTransaction.Type.DELIVERY_INBOUND, pt.getType());
        assertEquals(1000_000000L, pt.getShares());
        assertEquals(2600, pt.getAmount());
        assertEquals(2500, pt.getGrossValueAmount());
        assertEquals("[ESTIMATED] broker ref 123", pt.getNote());
        assertEquals(100L, pt.getUnit(Transaction.Unit.Type.FEE)
            .map(u -> u.getAmount().getAmount()).orElse(-1L).longValue());
    }

    @Test
    public void testNonzeroProvisionalDeliveryPersistsAndReadsBackPlain() throws Exception {
        roundTripNonzeroProvisional(false);
    }

    @Test
    public void testNonzeroProvisionalDeliveryPersistsAndReadsBackEncrypted() throws Exception {
        roundTripNonzeroProvisional(true);
    }

    private void roundTripUpdateAndReverse(boolean encrypted) throws Exception {
        File tmpFile = File.createTempFile("pp-delivery-persist-115-",
            encrypted ? ".portfolio" : ".xml");
        tmpFile.deleteOnExit();
        Client client = fixture(encrypted);
        String portfolioId = client.getPortfolios().get(0).getUUID();
        String securityId = client.getSecurities().get(0).getUUID();
        String accountId = client.getAccounts().get(0).getUUID();

        PpClient writer = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        writer.save(client);

        PpClient inserter = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Map<String, Object> result = inserter.insertTransaction(accountId, securityId,
            "DeliveryInbound", "2026-06-01", 10, 2.50, "SGD", 0, 0,
            "broker ref 123", null, portfolioId, true);
        String deliveryId = (String) result.get("transaction_id");

        // Update with confirm after a reload
        PpClient updater = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        updater.updateDelivery(deliveryId, securityId, null,
            12, 3.00, 0, 0, "broker confirmed", true);

        PpClient reader = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Client reloaded = reader.load();
        assertEquals(1, reloaded.getPortfolios().get(0).getTransactions().size());
        PortfolioTransaction pt = reloaded.getPortfolios().get(0).getTransactions().get(0);
        assertEquals(deliveryId, pt.getUUID());
        assertEquals(1200_000000L, pt.getShares());
        assertEquals(3600, pt.getAmount());
        assertEquals("broker confirmed", pt.getNote());

        // Reverse after a reload
        PpClient reverser = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Map<String, Object> reverseResult =
            reverser.reverseDelivery(deliveryId, securityId, null, "wrong portfolio");
        assertNotNull(reverseResult.get("transaction_id"));

        PpClient reader2 = encrypted ? new PpClient(tmpFile, PASSWORD) : new PpClient(tmpFile);
        Client reloaded2 = reader2.load();
        assertEquals(2, reloaded2.getPortfolios().get(0).getTransactions().size());
        Map<String, Object> q = reader2.querySecurity("Test");
        assertEquals(0.0, (Double) q.get("shares_held_display"), 0.001);
    }

    @Test
    public void testUpdateAndReversePersistPlain() throws Exception {
        roundTripUpdateAndReverse(false);
    }

    @Test
    public void testUpdateAndReversePersistEncrypted() throws Exception {
        roundTripUpdateAndReverse(true);
    }
}
