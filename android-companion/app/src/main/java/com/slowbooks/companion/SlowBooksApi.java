package com.slowbooks.companion;

import org.json.JSONObject;
import javax.net.ssl.HttpsURLConnection;
import java.io.*;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.UUID;

final class SlowBooksApi {
    static final class Refusal extends IOException {
        final int status;
        Refusal(int status) {
            super(status == 401 ? "Token rejected or revoked. Reconnect using a new device token."
                : status == 403 ? "This token is not allowed to perform that action."
                : status == 404 ? "No matching record was found."
                : status == 421 ? "This company is not served at this address."
                : status >= 300 && status < 400 ? "Redirect refused. Enter the final HTTPS server address."
                : "SlowBooks returned HTTP " + status + ".");
            this.status = status;
        }
    }
    static final class UnsafeIdentity extends IOException {
        UnsafeIdentity() { super("Server identity or company did not match the saved connection. No further requests will be sent."); }
    }
    static final class Record {
        final Protocol.RecordType type;
        final long id;
        final String summary;
        Record(Protocol.RecordType type,long id,String summary) {
            this.type=type; this.id=id; this.summary=summary;
        }
    }

    private static HttpsURLConnection open(String origin, String selector, String token, String path, String method) throws Exception {
        // Paths are supplied only by our fixed endpoint methods. No cookies, redirects,
        // custom trust manager, hostname override or HTTP downgrade.
        HttpsURLConnection c=(HttpsURLConnection)new URL(origin+path).openConnection();
        c.setInstanceFollowRedirects(false);
        c.setConnectTimeout(15000);
        c.setReadTimeout(30000);
        c.setUseCaches(false);
        c.setRequestMethod(method);
        c.setRequestProperty("Authorization","Bearer "+token);
        c.setRequestProperty("Accept","application/json");
        if (!selector.isEmpty()) c.setRequestProperty(Protocol.COMPANY,selector);
        return c;
    }
    private static JSONObject json(HttpsURLConnection c, int expectedStatus, String expectedCompany) throws Exception {
        int status=c.getResponseCode();
        if (status!=expectedStatus) throw new Refusal(status);
        if (expectedCompany!=null && !Protocol.servedMatches(expectedCompany,c.getHeaderField(Protocol.SERVED)))
            throw new UnsafeIdentity();
        String contentType=c.getContentType();
        if (contentType==null || !contentType.toLowerCase(java.util.Locale.ROOT).startsWith("application/json"))
            throw new IOException("Unexpected response format.");
        try (InputStream in=c.getInputStream(); ByteArrayOutputStream bytes=new ByteArrayOutputStream()) {
            Protocol.copy(in,bytes,4L*1024*1024);
            return new JSONObject(new String(bytes.toByteArray(), StandardCharsets.UTF_8));
        }
    }
    static Connection connect(String origin, String selector, String token) throws Exception {
        origin=Protocol.origin(origin); selector=Protocol.company(selector); token=Protocol.token(token);
        HttpsURLConnection c=open(origin,selector,token,"/api/whoami","GET");
        try {
            JSONObject identity=json(c,200,null);
            String file=identity.getString("company_file");
            if (!Protocol.servedMatches(file,c.getHeaderField(Protocol.SERVED))
                || (!selector.isEmpty() && !selector.equals(file))) throw new UnsafeIdentity();
            if (!"bookkeeper".equals(identity.getString("role")) || identity.isNull("label")
                || identity.getString("label").isEmpty())
                throw new IOException("Use an individually issued bookkeeper API token, not a browser sign-in.");
            // Resolve a blank selector once, then pin the explicit company file for every subsequent request.
            return new Connection(origin,file,file,identity.getString("company_name"),
                    identity.getString("label"),token,System.currentTimeMillis());
        } finally { c.disconnect(); }
    }
    static void verify(Connection saved) throws Exception {
        if (!Protocol.validTime(saved.issuedAt,System.currentTimeMillis()))
            throw new IOException("The local connection expired. Revoke the old token and reconnect.");
        Connection current=connect(saved.origin,saved.selector,saved.token);
        if (!saved.companyFile.equals(current.companyFile) || !saved.companyName.equals(current.companyName)
                || !saved.label.equals(current.label)) throw new UnsafeIdentity();
    }
    static Record lookup(Connection saved, Protocol.RecordType type, long id) throws Exception {
        verify(saved);
        return readRecord(saved,type,id);
    }
    private static Record readRecord(Connection saved, Protocol.RecordType type, long id) throws Exception {
        HttpsURLConnection c=open(saved.origin,saved.selector,saved.token,type.lookupPath(id),"GET");
        try {
            JSONObject r=json(c,200,saved.companyFile);
            if (r.getLong("id")!=id) throw new UnsafeIdentity();
            StringBuilder summary=new StringBuilder(type.title+" #"+id);
            append(summary,r,"bill_number","Bill number"); append(summary,r,"invoice_number","Invoice number");
            append(summary,r,"check_number","Check number"); append(summary,r,"reference","Reference");
            append(summary,r,"vendor_name","Vendor"); append(summary,r,"customer_name","Customer");
            append(summary,r,"bill_to_name","Bill to"); append(summary,r,"payee","Payee");
            append(summary,r,"date","Date"); append(summary,r,"total","Total");
            append(summary,r,"amount","Amount"); append(summary,r,"currency","Currency");
            append(summary,r,"status","Status");
            if (r.optBoolean("is_voided")) summary.append("\nVOIDED");
            return new Record(type,id,summary.toString());
        } finally { c.disconnect(); }
    }
    private static void append(StringBuilder out, JSONObject r, String key, String title) {
        if (r.has(key) && !r.isNull(key) && !r.optString(key).isEmpty())
            out.append("\n").append(title).append(": ").append(r.optString(key));
    }

    /** Only this method sends the multipart write, after an identity and record re-check. */
    static long upload(Connection saved, Record approved, File file, String filename, String mime, String hash) throws Exception {
        verify(saved);
        Record current=readRecord(saved,approved.type,approved.id);
        if (!approved.summary.equals(current.summary))
            throw new IOException("The record changed. Look it up again before attaching anything.");
        long size=file.length();
        if (size<=0 || size>Protocol.MAX_BYTES || !hash.equals(Protocol.sha256(file)))
            throw new IOException("The selected image changed. Capture it again.");
        String boundary="slowbooks-"+UUID.randomUUID();
        byte[] prefix=Protocol.multipartPrefix(boundary,filename,mime);
        byte[] suffix=Protocol.multipartSuffix(boundary);
        HttpsURLConnection c=open(saved.origin,saved.selector,saved.token,approved.type.attachmentPath(approved.id),"POST");
        try {
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type","multipart/form-data; boundary="+boundary);
            c.setFixedLengthStreamingMode(prefix.length+size+suffix.length);
            try (OutputStream out=c.getOutputStream(); InputStream in=new FileInputStream(file)) {
                out.write(prefix);
                if (Protocol.copy(in,out,size)!=size) throw new IOException("Image changed during upload.");
                out.write(suffix);
            }
            JSONObject response=json(c,201,saved.companyFile);
            if (!filename.equals(response.getString("filename")) || size!=response.getLong("file_size")
                    || !mime.equals(response.getString("mime_type")) || approved.id!=response.getLong("entity_id")
                    || !approved.type.entity.equals(response.getString("entity_type")))
                throw new IOException("Upload response did not match the requested attachment.");
            return Protocol.checkedId(response.getLong("id"));
        } finally { c.disconnect(); }
    }

    /** Download the stored original, streaming only into a digest, not another local file. */
    static boolean verifyBytes(Connection saved,long attachmentId,long expectedSize,String expectedHash) throws Exception {
        HttpsURLConnection c=open(saved.origin,saved.selector,saved.token,
                "/api/attachments/download/"+Protocol.checkedId(attachmentId),"GET");
        try {
            int status=c.getResponseCode();
            if (status!=200) throw new Refusal(status);
            if (!Protocol.servedMatches(saved.companyFile,c.getHeaderField(Protocol.SERVED))) throw new UnsafeIdentity();
            MessageDigest digest=MessageDigest.getInstance("SHA-256");
            long count;
            try (InputStream in=c.getInputStream(); OutputStream out=new java.security.DigestOutputStream(
                    new OutputStream(){ @Override public void write(int b) {} @Override public void write(byte[] b,int off,int len) {} },digest)) {
                count=Protocol.copy(in,out,expectedSize);
            }
            StringBuilder hex=new StringBuilder();
            for(byte b:digest.digest()) hex.append(String.format(java.util.Locale.ROOT,"%02x",b&255));
            return count==expectedSize && expectedHash.equals(hex.toString());
        } finally { c.disconnect(); }
    }
    private SlowBooksApi() {}
}
