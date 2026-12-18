#!/usr/bin/env bash
# Called only by beta-avd.sh on a fresh isolated runner.
set -euo pipefail
umask 077
lab=$1
avd=$2
repo=$PWD
bt="$ANDROID_HOME/build-tools/34.0.0"
jar="$ANDROID_HOME/platforms/android-34/android.jar"
src="$repo/.github/catalog"
mkdir -p "$lab/catalog/classes" "$lab/catalog/dex"
cd "$lab/catalog"
python3 -B "$repo/.github/catalog_trial.py" assets > manifest.json
javac --release 8 -cp "$jar" -d classes "$src/Catalog.java"
"$bt/d8" --min-api 10 --lib "$jar" --output dex classes/org/androbolic/catalog/*.class
"$bt/aapt" package -f -M "$src/AndroidManifest.xml" -A assets -I "$jar" -F unsigned.apk
(cd dex && "$bt/aapt" add ../unsigned.apk classes.dex)
"$bt/zipalign" -f 4 unsigned.apk aligned.apk
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Disposable catalog/' -keyout key.pem -out cert.pem 2>/dev/null
openssl pkcs8 -topk8 -nocrypt -in key.pem -outform DER -out key.pk8
"$bt/apksigner" sign --key key.pk8 --cert cert.pem --out catalog.apk aligned.apk
"$bt/apksigner" verify catalog.apk
cd "$repo"
python3 -B -u .github/beta-avd.py catalog "$avd" "$lab/catalog"
