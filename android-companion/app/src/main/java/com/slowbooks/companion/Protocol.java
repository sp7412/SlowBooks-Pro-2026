package com.slowbooks.companion;

import java.io.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.UUID;

/** No Android dependencies: request-boundary and file rules are JVM testable. */
final class Protocol {
    static final long MAX_BYTES = 50L * 1024 * 1024;
    static final long LOCAL_LIFETIME_MS = 30L * 24 * 60 * 60 * 1000;
    static final String COMPANY = "X-SlowBooks-Company";
    static final String SERVED = "X-SlowBooks-Company-Served";

    static String origin(String value) {
        try {
            URI u = URI.create(value.trim());
            if (!"https".equalsIgnoreCase(u.getScheme()) || u.getHost() == null
                    || u.getRawUserInfo() != null || u.getRawQuery() != null || u.getRawFragment() != null
                    || !(u.getRawPath().isEmpty() || u.getRawPath().equals("/"))
                    || u.getPort() == 0 || u.getPort() > 65535) throw new IllegalArgumentException();
            String authority = u.getHost() + (u.getPort() == -1 ? "" : ":" + u.getPort());
            if (!authority.equalsIgnoreCase(u.getRawAuthority())) throw new IllegalArgumentException();
            return "https://" + authority;
        } catch (RuntimeException e) {
            throw new IllegalArgumentException("Enter an HTTPS server address, without a path or credentials.");
        }
    }

    static String company(String value) {
        String s = value.trim();
        // A blank selector intentionally means the server's started company.
        // Restrict the first version to ASCII filenames safe in HTTP headers.
        if (!s.isEmpty() && (!s.matches("[A-Za-z0-9][A-Za-z0-9 ._-]{0,199}\\.db")
                || s.contains(".."))) throw new IllegalArgumentException("Enter the exact company .db filename, or leave blank for a single-company server.");
        return s;
    }

    static String token(String value) {
        String s = value.trim();
        if (!s.matches("sbp_[A-Za-z0-9_-]{43}")) throw new IllegalArgumentException("Paste a SlowBooks API token (sbp_…).");
        return s;
    }

    static boolean validTime(long issued, long now) {
        return issued > 0 && now >= issued && now - issued < LOCAL_LIFETIME_MS;
    }

    static boolean servedMatches(String expected, String actual) {
        return actual != null && actual.equals(expected);
    }

    enum RecordType {
        BILL("Vendor bill", "bill", "/api/bills/"),
        INVOICE("Customer invoice", "invoice", "/api/invoices/"),
        BANK_ENTRY("Register check / entry", "bank_entry", "/api/banking/entries/"),
        BILL_PAYMENT("Vendor payment", "bill_payment", "/api/bill-payments/"),
        PAYMENT("Customer payment", "payment", "/api/payments/");
        final String title, entity, lookup;
        RecordType(String t, String e, String l) { title = t; entity = e; lookup = l; }
        @Override public String toString() { return title; }
        String lookupPath(long id) { return lookup + checkedId(id); }
        String attachmentPath(long id) { return "/api/attachments/" + entity + "/" + checkedId(id); }
    }

    static long checkedId(long id) {
        if (id <= 0) throw new IllegalArgumentException("Enter a positive record ID.");
        return id;
    }

    static String filename(String mime) {
        String ext;
        switch (mime) {
            case "image/jpeg": ext = ".jpg"; break;
            case "image/png": ext = ".png"; break;
            case "image/webp": ext = ".webp"; break;
            default: throw new IllegalArgumentException("Choose a JPEG, PNG or WebP image.");
        }
        return "mobile-" + UUID.randomUUID() + ext;
    }

    static String sniff(byte[] b) {
        if (b.length >= 3 && (b[0]&255)==255 && (b[1]&255)==216 && (b[2]&255)==255) return "image/jpeg";
        if (b.length >= 8 && (b[0]&255)==137 && b[1]=='P' && b[2]=='N' && b[3]=='G'
                && b[4]==13 && b[5]==10 && b[6]==26 && b[7]==10) return "image/png";
        if (b.length >= 12 && new String(b,0,4,StandardCharsets.US_ASCII).equals("RIFF")
                && new String(b,8,4,StandardCharsets.US_ASCII).equals("WEBP")) return "image/webp";
        throw new IllegalArgumentException("Choose a JPEG, PNG or WebP image.");
    }

    /** Copies original bytes only; no re-encoding, with a strict upper bound. */
    static long copy(InputStream in, OutputStream out, long max) throws IOException {
        byte[] buffer = new byte[16384];
        long count = 0;
        int n;
        while ((n = in.read(buffer)) != -1) {
            if (n == 0) continue;
            if (n > max - count) throw new IOException("File exceeds the size limit.");
            out.write(buffer, 0, n);
            count += n;
        }
        return count;
    }

    static String sha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(file)) {
            byte[] b = new byte[16384];
            int n;
            while ((n = in.read(b)) != -1) digest.update(b, 0, n);
        }
        StringBuilder out = new StringBuilder(64);
        for (byte b : digest.digest()) out.append(String.format(Locale.ROOT,"%02x", b & 255));
        return out.toString();
    }

    static byte[] multipartPrefix(String boundary, String filename, String mime) {
        if (!boundary.matches("[A-Za-z0-9-]+") || !filename.matches("mobile-[0-9a-f-]+\\.(jpg|png|webp)")
                || !(mime.equals("image/jpeg") || mime.equals("image/png") || mime.equals("image/webp")))
            throw new IllegalArgumentException("Invalid upload metadata.");
        return ("--"+boundary+"\r\nContent-Disposition: form-data; name=\"file\"; filename=\""+filename
                +"\"\r\nContent-Type: "+mime+"\r\n\r\n").getBytes(StandardCharsets.US_ASCII);
    }
    static byte[] multipartSuffix(String boundary) {
        return ("\r\n--"+boundary+"--\r\n").getBytes(StandardCharsets.US_ASCII);
    }
    private Protocol() {}
}
