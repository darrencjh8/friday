package name.abuchen.portfolio.cli;

import java.io.File;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;

public class Main {
    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();

    public static void main(String[] args) {
        if (args.length == 0 || args[0].equals("--help") || args[0].equals("-h")) {
            printHelp();
            return;
        }

        try {
            String command = args[0];
            Map<String, String> params = parseArgs(args);

            if (command.equals("pp-oauth-login")) {
                // No portfolio file needed (and none may exist on the login
                // machine), so this runs before PpClient construction.
                System.out.println(GSON.toJson(PpOauth.login(params)));
                return;
            }

            File file = new File(params.getOrDefault("file", "/data/portfolio.xml"));
            String password = params.get("password");
            PpClient ppc = password != null
                ? new PpClient(file, password.toCharArray())
                : new PpClient(file);

            Object result;
            switch (command) {
                case "accounts":
                    result = ppc.listAccounts();
                    break;
                case "securities":
                    result = ppc.listSecurities();
                    break;
                case "insert":
                    result = ppc.insertTransaction(
                            require(params, "account-id"),
                            params.get("security-id"),
                            require(params, "type"),
                            require(params, "date"),
                            parseFiniteNonNegative(params.getOrDefault("shares", "0"), "shares"),
                            parseFiniteNonNegative(require(params, "price"), "price"),
                            require(params, "currency"),
                            parseFiniteNonNegative(params.getOrDefault("fees", "0"), "fees"),
                            parseFiniteNonNegative(params.getOrDefault("taxes", "0"), "taxes"),
                            params.getOrDefault("notes", ""),
                            params.get("offset-account-id"),
                            params.get("portfolio-id"),
                            params.containsKey("provisional")
                    );
                    break;
                case "update-delivery":
                    result = ppc.updateDelivery(
                            require(params, "transaction-id"),
                            require(params, "expected-security-id"),
                            params.containsKey("expected-shares")
                                ? parseFiniteNonNegative(params.get("expected-shares"), "expected-shares")
                                : null,
                            parseFiniteNonNegative(require(params, "shares"), "shares"),
                            parseFiniteNonNegative(require(params, "price"), "price"),
                            parseFiniteNonNegative(params.getOrDefault("fees", "0"), "fees"),
                            parseFiniteNonNegative(params.getOrDefault("taxes", "0"), "taxes"),
                            params.get("notes"),
                            params.containsKey("confirm")
                    );
                    break;
                case "reverse-delivery":
                    result = ppc.reverseDelivery(
                            require(params, "transaction-id"),
                            require(params, "expected-security-id"),
                            params.containsKey("expected-shares")
                                ? parseFiniteNonNegative(params.get("expected-shares"), "expected-shares")
                                : null,
                            params.get("notes")
                    );
                    break;
                case "delete-cash":
                    result = ppc.deleteCashItem(
                            require(params, "transaction-id"),
                            require(params, "expected-date"),
                            parseFiniteNonNegative(require(params, "expected-amount"), "expected-amount")
                    );
                    break;
                case "balance":
                    result = ppc.updateBalance(
                            require(params, "account-id"),
                            parseFinite(require(params, "amount"), "amount"),
                            require(params, "currency"),
                            require(params, "date"),
                            params.getOrDefault("notes", "")
                    );
                    break;
                case "create-account":
                    result = ppc.createAccount(
                            require(params, "type"),
                            require(params, "name"),
                            params.get("currency"),
                            params.get("reference-account-id")
                    );
                    break;
                case "taxonomy":
                    String namesRaw = require(params, "names");
                    List<String> names = Arrays.asList(namesRaw.split(","));
                    result = ppc.queryTaxonomies(names);
                    break;
                case "portfolio":
                    result = ppc.dumpPortfolio();
                    break;
                case "transactions":
                    result = ppc.dumpTransactions();
                    break;
                case "status":
                    result = ppc.getStatus(Integer.parseInt(
                            params.getOrDefault("history-months", "0")));
                    break;
                case "query":
                    result = ppc.querySecurity(
                        require(params, "search"),
                        params.get("account-id")
                    );
                    break;
                case "update-prices":
                    result = ppc.updatePrices();
                    break;
                case "import":
                    result = ppc.importIbkr(
                            new File(require(params, "ibkr-xml")),
                            params.getOrDefault("ibkr-sgd-account", ""),
                            params.getOrDefault("ibkr-usd-account", ""),
                            params.getOrDefault("ibkr-portfolio-account", "")
                    );
                    break;
                default:
                    System.err.println(GSON.toJson(Map.of(
                            "error", "Unknown command: " + command,
                            "available", List.of("accounts", "securities", "insert", "balance", "taxonomy", "portfolio")
                    )));
                    throw new IllegalArgumentException("Unknown command: " + command);
            }

            System.out.println(GSON.toJson(result));

        } catch (Exception e) {
            System.err.println(GSON.toJson(Map.of("error", e.getMessage())));
            throw new RuntimeException(e.getMessage(), e);
        }
    }

    private static Map<String, String> parseArgs(String[] args) {
        Map<String, String> params = new java.util.LinkedHashMap<>();
        for (int i = 1; i < args.length; i++) {
            String arg = args[i];
            if (arg.startsWith("--")) {
                String key = arg.substring(2);
                if (i + 1 < args.length && !args[i + 1].startsWith("--")) {
                    params.put(key, args[i + 1]);
                    i++;
                } else {
                    params.put(key, "true");
                }
            } else if (arg.startsWith("-")) {
                String key = arg.substring(1);
                if (i + 1 < args.length && !args[i + 1].startsWith("-")) {
                    params.put(key, args[i + 1]);
                    i++;
                } else {
                    params.put(key, "true");
                }
            }
        }
        return params;
    }

    private static String require(Map<String, String> params, String key) {
        String value = params.get(key);
        if (value == null || value.isEmpty()) {
            throw new IllegalArgumentException("Missing required parameter: " + key);
        }
        return value;
    }

    private static double parseFiniteNonNegative(String raw, String name) {
        double value = Double.parseDouble(raw);
        if (!Double.isFinite(value) || value < 0) {
            throw new IllegalArgumentException(
                name + " must be a finite non-negative number, got: " + raw);
        }
        return value;
    }

    private static double parseFinite(String raw, String name) {
        double value = Double.parseDouble(raw);
        if (!Double.isFinite(value)) {
            throw new IllegalArgumentException(
                name + " must be a finite number, got: " + raw);
        }
        return value;
    }

    private static void printHelp() {
        System.out.println("Portfolio Performance CLI Tool");
        System.out.println();
        System.out.println("Usage: java -jar pp-cli.jar <command> [options]");
        System.out.println();
        System.out.println("Commands:");
        System.out.println("  accounts    --file <path>              List all accounts and portfolios");
        System.out.println("  securities  --file <path>              List all securities");
        System.out.println("  insert      --file <path> --account-id <id> [--security-id <id>]");
        System.out.println("              --type <Buy|Sell|Dividend|Deposit|Withdrawal|Fee|Tax|Interest|InterestCharge|DeliveryInbound>");
        System.out.println("              --date <YYYY-MM-DD> --shares <n>");
        System.out.println("              --price <n> --currency <CODE>");
        System.out.println("              [--fees <n>] [--taxes <n>] [--notes <text>]");
        System.out.println("              [--portfolio-id <id>] [--provisional]");
        System.out.println("  update-delivery --file <path> --transaction-id <uuid>");
        System.out.println("              --expected-security-id <id> [--expected-shares <n>]");
        System.out.println("              --shares <n> --price <n> [--fees <n>] [--taxes <n>]");
        System.out.println("              [--notes <text>] [--confirm]");
        System.out.println("  reverse-delivery --file <path> --transaction-id <uuid>");
        System.out.println("              --expected-security-id <id> [--expected-shares <n>]");
        System.out.println("              [--notes <text>]");
        System.out.println("  balance     --file <path> --account-id <id> --amount <n>");
        System.out.println("              --currency <CODE> --date <YYYY-MM-DD> [--notes <text>]");
        System.out.println("  create-account --file <path> --type <deposit|securities> --name <text>");
        System.out.println("              [--currency <CODE>]              (deposit: required)");
        System.out.println("              [--reference-account-id <id>]    (securities: required, links its cash account; re-links an existing one)");
        System.out.println("  taxonomy    --file <path> --names <tax1,tax2,...>");
        System.out.println("  portfolio   --file <path>              Dump full portfolio structure");
        System.out.println("  transactions --file <path>             Dump all transaction hashes");
        System.out.println("  status      --file <path>              Portfolio performance summary");
        System.out.println("  query       --file <path> --search <t> Query security by ticker/ISIN");
        System.out.println("  update-prices --file <path>          Refresh all security prices from their quote feeds");
        System.out.println("  pp-oauth-login [--token-file <path>] [--code <url-or-code>]");
        System.out.println("              One-time browser login for PP-feed (\"PP\") securities; writes a");
        System.out.println("              refresh-token file (PP_TOKEN_FILE env, default ~/.portfolio-performance/token_storage)");
        System.out.println("  --help, -h                             Show this help");
    }
}
