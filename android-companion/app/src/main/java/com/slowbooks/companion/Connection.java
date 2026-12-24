package com.slowbooks.companion;

import org.json.JSONObject;

/** The verified identity is saved alongside the secret in the same ciphertext. */
final class Connection {
    final String origin, selector, companyFile, companyName, label, token;
    final long issuedAt;

    Connection(String origin, String selector, String file, String name, String label, String token, long issuedAt) {
        this.origin = Protocol.origin(origin);
        this.selector = Protocol.company(selector);
        this.companyFile = Protocol.company(file);
        if (!this.selector.isEmpty() && !this.selector.equals(this.companyFile))
            throw new IllegalArgumentException("The selected company did not match the server response.");
        if (label.isEmpty()) throw new IllegalArgumentException("A device token is required.");
        this.companyName = name;
        this.label = label;
        this.token = Protocol.token(token);
        this.issuedAt = issuedAt;
    }

    JSONObject json() throws Exception {
        return new JSONObject().put("origin",origin).put("selector",selector)
                .put("companyFile",companyFile).put("companyName",companyName)
                .put("label",label).put("token",token).put("issuedAt",issuedAt);
    }
    static Connection parse(JSONObject j) throws Exception {
        return new Connection(j.getString("origin"),j.getString("selector"),
                j.getString("companyFile"),j.getString("companyName"),j.getString("label"),
                j.getString("token"),j.getLong("issuedAt"));
    }
    String companyDisplay() {
        return (companyName.isEmpty() ? "Company" : companyName)
                + (companyFile.isEmpty() ? "" : " ("+companyFile+")");
    }
}
