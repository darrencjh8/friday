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
 * (friday-persona #111).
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
}
