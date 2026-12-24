#!/usr/bin/env sh
# Run pure Java contract checks without Gradle or the Android SDK.
set -eu
cd "$(dirname "$0")/.."
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT HUP INT TERM
# Some minimal JDK images expose the compiler module but omit javac and ct.sym.
if command -v javac >/dev/null 2>&1; then
    set -- javac --release 17
else
    set -- java com.sun.tools.javac.Main -source 17 -target 17
fi
"$@" -d "$out" \
    app/src/main/java/com/slowbooks/companion/Protocol.java \
    app/src/test/java/com/slowbooks/companion/ProtocolSelfTest.java
java -cp "$out" com.slowbooks.companion.ProtocolSelfTest
