package com.slowbooks.companion;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Only an AES-GCM encrypted connection blob is persisted. No passwords or cookies. */
final class CredentialStore {
    private static final String ALIAS = "slowbooks-companion-v1";
    private static final byte[] AAD = "slowbooks-companion-connection-v1".getBytes(StandardCharsets.UTF_8);
    private final SharedPreferences prefs;

    CredentialStore(Context context) {
        prefs = context.getSharedPreferences("device_connection", Context.MODE_PRIVATE);
    }
    private KeyStore keys() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        return ks;
    }
    private SecretKey key(boolean create) throws Exception {
        KeyStore ks = keys();
        if (ks.containsAlias(ALIAS)) return (SecretKey)ks.getKey(ALIAS,null);
        if (!create) throw new IllegalStateException("Device key unavailable.");
        KeyGenerator gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        gen.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).setRandomizedEncryptionRequired(true).build());
        return gen.generateKey();
    }
    void save(Connection connection) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE,key(true));
        cipher.updateAAD(AAD);
        byte[] sealed = cipher.doFinal(connection.json().toString().getBytes(StandardCharsets.UTF_8));
        if (!prefs.edit().putString("ciphertext",Base64.encodeToString(sealed,Base64.NO_WRAP))
                .putString("iv",Base64.encodeToString(cipher.getIV(),Base64.NO_WRAP)).commit())
            throw new IllegalStateException("The device could not save the connection.");
    }
    Connection load() throws Exception {
        String ciphertext = prefs.getString("ciphertext",null);
        if (ciphertext == null) return null;
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,key(false),
                new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),Base64.NO_WRAP)));
        cipher.updateAAD(AAD);
        Connection result = Connection.parse(new JSONObject(new String(
                cipher.doFinal(Base64.decode(ciphertext,Base64.NO_WRAP)),StandardCharsets.UTF_8)));
        if (!Protocol.validTime(result.issuedAt,System.currentTimeMillis())) {
            clear();
            return null;
        }
        return result;
    }
    void clear() throws Exception {
        // Remove the key even if removing the encrypted preference fails.
        try {
            keys().deleteEntry(ALIAS);
        } finally {
            if (!prefs.edit().clear().commit())
                throw new IllegalStateException("Unable to clear encrypted storage.");
        }
    }
}
