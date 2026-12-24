package com.slowbooks.companion;

/** Keep a dedicated provider class so capture grants are isolated from other providers. */
public final class CaptureProvider extends androidx.core.content.FileProvider {
    public CaptureProvider() { super(); }
}
