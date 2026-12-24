package org.slowbooks.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.net.URI;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

/** Connection and identity screen only. No books are cached on the device. */
public final class MainActivity extends Activity {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private CredentialVault vault;
    private LinearLayout body;
    private TextView status;
    private Button action;
    private Button forget;
    private EditText endpoint;
    private EditText company;
    private EditText token;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_SECURE,
                WindowManager.LayoutParams.FLAG_SECURE);
        vault = new CredentialVault(this);
        render();
    }

    private void render() {
        endpoint = company = token = null;
        forget = null;
        ScrollView scroll = new ScrollView(this);
        body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (24 * getResources().getDisplayMetrics().density);
        body.setPadding(pad, pad, pad, pad);
        scroll.addView(body);
        setContentView(scroll);

        TextView heading = text("SlowBooks Mobile");
        heading.setTextSize(26);
        if (vault.hasConnection()) {
            text("Saved device connection. Verify it against your server before use.");
            action = button("Verify connection");
            action.setOnClickListener(v -> verifySaved());
            forget = button("Forget this device connection");
            forget.setOnClickListener(v -> confirmForget());
        } else {
            text("Create a dedicated read-only API token in SlowBooks Settings → Users and security → API Tokens. Do not enable optional backup, payroll or import access.");
            endpoint = field("Server address (https://)", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
            company = field("Company .db filename (optional)", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
            token = field("One-time displayed sbp_ token", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
            action = button("Verify server and company");
            action.setOnClickListener(v -> enroll());
        }
        status = text("");
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
    }

    private TextView text(String value) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(16);
        int margin = (int) (12 * getResources().getDisplayMetrics().density);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.bottomMargin = margin;
        body.addView(view, p);
        return view;
    }

    private EditText field(String hint, int type) {
        text(hint);
        EditText field = new EditText(this);
        field.setSingleLine(true);
        field.setInputType(type);
        field.setSaveEnabled(false);
        field.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        if (android.os.Build.VERSION.SDK_INT >= 26) {
            field.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        }
        body.addView(field, new LinearLayout.LayoutParams(-1, -2));
        return field;
    }

    private Button button(String title) {
        Button b = new Button(this);
        b.setText(title);
        body.addView(b, new LinearLayout.LayoutParams(-1, -2));
        return b;
    }

    private void busy(boolean value) {
        action.setEnabled(!value);
        if (forget != null) forget.setEnabled(!value);
        if (endpoint != null) endpoint.setEnabled(!value);
        if (company != null) company.setEnabled(!value);
        if (token != null) token.setEnabled(!value);
    }

    private void onUi(Runnable job) {
        runOnUiThread(() -> {
            if (!isDestroyed() && !isFinishing()) job.run();
        });
    }

    private void enroll() {
        final URI server;
        final String filename = company.getText().toString();
        final String secret = token.getText().toString();
        try {
            server = Connection.origin(endpoint.getText().toString().trim());
            Connection.validateCompany(filename);
            Connection.validateToken(secret);
        } catch (IllegalArgumentException e) {
            status.setText(e.getMessage());
            return;
        }
        token.setText("");
        new AlertDialog.Builder(this)
                .setTitle("Trust this server?")
                .setMessage("Your token will be sent over HTTPS to " + server
                        + ". Only continue if this is your own trusted SlowBooks server.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Verify", (d, which) -> check(server, filename, secret, true))
                .show();
    }

    private void verifySaved() {
        busy(true);
        status.setText("Checking saved connection…");
        worker.execute(() -> {
            try {
                JSONObject data = vault.load();
                URI server = Connection.origin(data.getString("server"));
                perform(server, data.getString("company"), data.getString("token"), false);
            } catch (Connection.Failure e) {
                failure(e.getMessage());
            } catch (Exception e) {
                failure("Could not verify saved connection. Check server, certificate and token, or forget it and re-enroll.");
            }
        });
    }

    private void check(URI server, String filename, String secret, boolean enrollment) {
        busy(true);
        status.setText("Verifying server and company…");
        worker.execute(() -> {
            try {
                perform(server, filename, secret, enrollment);
            } catch (Connection.Failure e) {
                failure(e.getMessage());
            } catch (Exception e) {
                failure("Could not verify server identity. Check HTTPS, certificate, company and read-only token.");
            }
        });
    }

    private void perform(URI server, String filename, String secret, boolean enrollment) throws Exception {
        Connection.Reply reply = Connection.whoami(server, secret, filename);
        JSONObject identity = new JSONObject(reply.json);
        String resolved = requiredString(identity, "company_file");
        String companyName = requiredString(identity, "company_name");
        String role = requiredString(identity, "role");
        String label = requiredString(identity, "label");
        Object endsWithMaker = identity.get("ends_with_maker");
        if (!(endsWithMaker instanceof Boolean)) throw new IllegalArgumentException("Invalid identity");
        Connection.verifyIdentity(filename, enrollment, reply.companyHeader, resolved, role, label,
                (Boolean) endsWithMaker);

        // Show the verified company before persisting a credential. Server
        // response strings are never interpreted as HTML nor written to logs.
        String summary = "Company: " + companyName + "\nCompany file: "
                + (resolved.isEmpty() ? "(database without a file name)" : resolved)
                + "\nRole: read-only\nDevice token: " + label + "\nServer: " + server;
        onUi(() -> {
            if (!enrollment) {
                status.setText("Verified\n" + summary);
                busy(false);
                return;
            }
            new AlertDialog.Builder(this)
                    .setTitle("Save verified connection?")
                    .setMessage(summary)
                    .setNegativeButton("Cancel", (d, which) -> busy(false))
                    .setOnCancelListener(d -> busy(false))
                    .setPositiveButton("Save", (d, which) -> worker.execute(() -> {
                        try {
                            vault.save(server.toString(), resolved, secret);
                            onUi(() -> {
                                render();
                                status.setText("Verified and encrypted on this device\n" + summary);
                            });
                        } catch (Exception e) {
                            failure("Unable to save encrypted connection. Nothing was saved in plaintext.");
                        }
                    })).show();
        });
    }

    private static String requiredString(JSONObject object, String key) throws Exception {
        Object value = object.get(key);
        if (!(value instanceof String)) throw new IllegalArgumentException("Invalid identity");
        return (String) value;
    }

    private void failure(String message) {
        onUi(() -> {
            status.setText(message);
            busy(false);
        });
    }

    private void confirmForget() {
        new AlertDialog.Builder(this)
                .setTitle("Forget this connection?")
                .setMessage("This destroys the locally stored credential. It does not revoke the token on the server. Revoke it in SlowBooks Settings → API Tokens, especially if this device is lost or retired.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Forget locally", (d, which) -> {
                    busy(true);
                    worker.execute(() -> {
                        try {
                            vault.forget();
                            onUi(() -> {
                                render();
                                status.setText("Local connection forgotten. Revoke the original token on the server.");
                            });
                        } catch (Exception e) {
                            failure("Could not complete local removal. Revoke the token on the server.");
                        }
                    });
                }).show();
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}
