#!/usr/bin/env bash
# Rebuilds phonetabs/data/helper.jar (only needed after changing the Java files).
set -euo pipefail
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-$HOME/android-sdk}"
JAVAC="${JAVAC:-$(command -v javac || ls "$HOME"/jdk-17/*/bin/javac | head -1)}"
D8="$(ls -d "$SDK"/build-tools/*/d8 | sort -V | tail -1)"
JAR="$(ls -d "$SDK"/platforms/android-*/android.jar | sort -V | tail -1)"
OUT="$(mktemp -d)"
"$JAVAC" -nowarn -source 8 -target 8 -cp "$JAR" -d "$OUT" src/phonetabs/*.java
"$D8" --release --min-api 26 --lib "$JAR" --output "$OUT/helper.jar" "$OUT"/phonetabs/*.class
install -Dm644 "$OUT/helper.jar" ../phonetabs/data/helper.jar
rm -r -- "$OUT"
