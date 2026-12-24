package org.slowbooks.mobile;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.cert.Certificate;
import java.util.List;
import java.util.Map;
import javax.net.ssl.HttpsURLConnection;

public final class ConnectionTest {
    private static final String TOKEN = "sbp_" + "A".repeat(43);
    private static final URI SERVER = Connection.origin("https://books.example:8443/");
    private static int checks;
    interface Checked { void run() throws Exception; }
    static void check(boolean condition) {
        if (!condition) throw new AssertionError("check " + (checks + 1));
        checks++;
    }
    static void refuses(Class<? extends Throwable> kind, Checked action) throws Exception {
        try {
            action.run();
            throw new AssertionError("Expected " + kind.getName());
        } catch (Throwable e) {
            if (!kind.isInstance(e)) throw e;
            checks++;
        }
    }

    static final class Fake extends HttpsURLConnection {
        int status = 200;
        String type = "application/json; charset=utf-8";
        byte[] body = "{}".getBytes(StandardCharsets.UTF_8);
        Map<String, List<String>> headers = Map.of(Connection.SERVED, List.of("Farm.db"));
        boolean disconnected;
        boolean readBody;
        Fake() throws Exception { super(new URL("https://books.example/api/whoami")); }
        @Override public int getResponseCode() { return status; }
        @Override public String getContentType() { return type; }
        @Override public Map<String, List<String>> getHeaderFields() { return headers; }
        @Override public InputStream getInputStream() {
            readBody = true;
            return new ByteArrayInputStream(body);
        }
        @Override public void disconnect() { disconnected = true; }
        @Override public boolean usingProxy() { return false; }
        @Override public void connect() {}
        @Override public String getCipherSuite() { return "test-only"; }
        @Override public Certificate[] getLocalCertificates() { return null; }
        @Override public Certificate[] getServerCertificates() { return null; }
    }

    public static void main(String[] args) throws Exception {
        check(SERVER.toString().equals("https://books.example:8443"));
        check(Connection.origin("https://127.0.0.1").getHost().equals("127.0.0.1"));
        for (String bad : List.of("http://books.example", "https://user@books.example",
                "https://books.example/x", "https://books.example?q=x", "https://books.example#x",
                "https://books.example:65536", "https://books.example:0", "https://books.example:",
                "//books.example", "https://", "https://books.example/../api")) {
            refuses(IllegalArgumentException.class, () -> Connection.origin(bad));
        }
        Connection.validateToken(TOKEN);
        for (String bad : List.of("token", "sbp_short", TOKEN + "\n", TOKEN + " ", "SBP_" + "A".repeat(43))) {
            refuses(IllegalArgumentException.class, () -> Connection.validateToken(bad));
        }
        Connection.validateCompany("");
        Connection.validateCompany("Farm 2026.db");
        for (String bad : List.of(" Farm.db", "Farm.db ", "Farm\r\n.db", "Farm", "../Farm.db", "folder\\Farm.db", "Farm.db\u007f", "Färm.db")) {
            refuses(IllegalArgumentException.class, () -> Connection.validateCompany(bad));
        }
        Connection.verifyIdentity("Farm.db", true, "Farm.db", "Farm.db", "readonly", "Android", false);
        Connection.verifyIdentity("", true, "Farm.db", "Farm.db", "readonly", "Android", false);
        Connection.verifyIdentity("", false, "", "", "readonly", "Android", false);
        for (String badRole : List.of("admin", "bookkeeper", "accountant", "", "READONLY")) {
            refuses(IOException.class, () -> Connection.verifyIdentity("Farm.db", true, "Farm.db",
                    "Farm.db", badRole, "Android", false));
        }
        refuses(IOException.class, () -> Connection.verifyIdentity("Farm.db", true, "Other.db", "Other.db",
                "readonly", "Android", false));
        refuses(IOException.class, () -> Connection.verifyIdentity("Farm.db", true, "Other.db", "Farm.db",
                "readonly", "Android", false));
        refuses(IOException.class, () -> Connection.verifyIdentity("", false, "Farm.db", "Farm.db",
                "readonly", "Android", false));
        refuses(IOException.class, () -> Connection.verifyIdentity("Farm.db", false, "Farm.db", "Farm.db",
                "readonly", null, false));
        refuses(IOException.class, () -> Connection.verifyIdentity("Farm.db", false, "Farm.db", "Farm.db",
                "readonly", "AI assistant (relay)", false));
        refuses(IOException.class, () -> Connection.verifyIdentity("Farm.db", false, "Farm.db", "Farm.db",
                "readonly", "Android", true));

        Fake good = new Fake();
        Connection.Reply result = Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> {
            check(uri.toString().equals("https://books.example:8443/api/whoami"));
            return good;
        });
        check(result.companyHeader.equals("Farm.db"));
        check(result.json.equals("{}"));
        check(!good.getInstanceFollowRedirects());
        check(!good.getUseCaches());
        check(good.getRequestMethod().equals("GET"));
        check(good.getRequestProperty("Authorization").equals("Bearer " + TOKEN));
        check(good.getRequestProperty(Connection.COMPANY).equals("Farm.db"));
        check(good.getRequestProperty("Cookie") == null);
        check(good.readBody && good.disconnected);

        Fake def = new Fake();
        Connection.whoami(SERVER, TOKEN, "", uri -> def);
        check(def.getRequestProperty(Connection.COMPANY) == null);

        for (int status : new int[]{301, 302, 307, 308, 401, 403, 421, 503}) {
            Fake failing = new Fake();
            failing.status = status;
            try {
                Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> failing);
                throw new AssertionError("Status should fail");
            } catch (Connection.Failure e) {
                check(e.status == status && !e.getMessage().contains(TOKEN));
                check(!failing.readBody && failing.disconnected);
                check(!failing.getInstanceFollowRedirects());
            }
        }
        Fake missing = new Fake();
        missing.headers = Map.of();
        refuses(IOException.class, () -> Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> missing));
        Fake repeated = new Fake();
        repeated.headers = Map.of(Connection.SERVED, List.of("Farm.db", "Other.db"));
        refuses(IOException.class, () -> Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> repeated));
        Fake caseRepeated = new Fake();
        caseRepeated.headers = Map.of(Connection.SERVED, List.of("Farm.db"), Connection.SERVED.toLowerCase(),
                List.of("Other.db"));
        refuses(IOException.class, () -> Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> caseRepeated));
        Fake html = new Fake();
        html.type = "text/html";
        refuses(IOException.class, () -> Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> html));
        Fake tooBig = new Fake();
        tooBig.body = new byte[65_537];
        refuses(IOException.class, () -> Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> tooBig));
        Fake badUtf8 = new Fake();
        badUtf8.body = new byte[]{(byte) 0xff};
        refuses(IOException.class, () -> Connection.whoami(SERVER, TOKEN, "Farm.db", uri -> badUtf8));
        System.out.println("PASS: " + checks + " connection-policy assertions (mock transport)");
    }
}
