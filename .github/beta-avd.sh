#!/usr/bin/env bash
set -euo pipefail
umask 077
harness=$(realpath "$(dirname "$0")/beta-avd.py")
lab=$(mktemp -d)
export ANDROID_AVD_HOME="$lab/avd"
mkdir -p "$ANDROID_AVD_HOME"
export ANDROID_SDK_ROOT="${ANDROID_HOME:?Runner Android SDK is required}"
export PATH="$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"
repo=$(pwd)
[[ "$(git rev-parse HEAD)" == "${EXPECTED_SHA:?Expected commit is required}" ]]

test -c /dev/kvm
sudo chown root:"$(id -gn)" /dev/kvm
sudo chmod 0660 /dev/kvm
python3 - <<'PY'
import fcntl, os
with open('/dev/kvm','r+b',buffering=0) as kvm:
    v=fcntl.ioctl(kvm,0xAE00)
    assert v==12, v
    os.close(fcntl.ioctl(kvm,0xAE01,0))
    print('KVM API 12 and KVM_CREATE_VM passed',flush=True)
PY

case "$ANDROID_API" in 10|15|19|21|23|25|28|30|34|36|37) ;; *) exit 2 ;; esac
abi=x86_64
profile=pixel_6
if (( ANDROID_API <= 25 )); then
  abi=x86
  profile=Nexus\ 5
fi
image="system-images;android-$ANDROID_API;google_apis;$abi"
if (( ANDROID_API < 24 )); then image="system-images;android-$ANDROID_API;default;$abi"; fi
if (( ANDROID_API == 10 )); then image="system-images;android-10;google_apis;x86"; fi
if (( ANDROID_API == 37 )); then image="system-images;android-37.0;default;$abi"; fi
packages=( 'emulator' "$image" )
if [[ "${CATALOG_TRIAL:-no}" == yes || ( "$ACCEPTANCE_MODE" != legacy && "$ACCEPTANCE_MODE" != inspect ) ]]; then
  packages+=( 'platforms;android-34' 'build-tools;34.0.0' )
fi
if [[ "$ACCEPTANCE_MODE" == maintenance || "$ACCEPTANCE_MODE" == combined ]]; then
  packages+=( 'ndk;27.3.13750724' )
fi
sdkmanager --install "${packages[@]}"
if [[ "$ANDROID_API" == 34 && ( "$ACCEPTANCE_MODE" == maintenance || "$ACCEPTANCE_MODE" == combined ) ]]; then
  python3 -B - <<'PY'
from pathlib import Path
import os
from androbolic import quarantine_provision as q
compiler = q._compiler(Path(os.environ["ANDROID_HOME"]) / "ndk/27.3.13750724")
for name, abi in q._ABIS.items():
    first = q._build(compiler, abi)
    assert first == q._build(compiler, abi), name
    print(f"PASS reproducible helper build for {name}.")
PY
fi
emulator -accel-check
if [[ "${OPEN_ADB_TRIAL:-no}" == yes ]]; then
  # shellcheck source=.github/open-adb.sh
  source .github/open-adb.sh
fi
adb version
avd="androbolic-${ACCEPTANCE_MODE}-ci"
printf 'no\n' | avdmanager create avd --name "$avd" --package "$image" --device "$profile"
sed -i -E '/^hw\.(cpu\.ncore|ramSize)=/d' "$ANDROID_AVD_HOME/$avd.avd/config.ini"
ram=3072
if (( ANDROID_API < 24 )); then ram=1536; fi
if (( ANDROID_API < 17 )); then ram=768; fi
printf '\nhw.cpu.ncore=2\nhw.ramSize=%s\n' "$ram" >> "$ANDROID_AVD_HOME/$avd.avd/config.ini"
if [[ "$ACCEPTANCE_MODE" == pressure ]]; then
  [[ "$ANDROID_API" == 25 || "$ANDROID_API" == 34 ]]
  ram=1536
  if [[ "$ANDROID_API" == 34 ]]; then ram=2048; fi
  if [[ "${MULTITASK_TRIAL:-no}" == yes && "$ANDROID_API" == 25 ]]; then ram=1024; fi
  cores=1
  # The separate memory-only rehearsal has no CPU competitor. Give the
  # Android 14 system services another core during boot and throughout both cycles.
  if [[ "${RC_MEMORY_ONLY:-no}" == yes ]]; then cores=2; fi
  # The return experiment recreates two tasks for each visit. Leave Nougat
  # two vCPUs throughout, still under contention from four fixture readers.
  if [[ "${RETURN_TRIAL:-no}" == yes && "$ANDROID_API" == 25 ]]; then cores=2; fi
  sed -i -E '/^hw\.(cpu\.ncore|ramSize|lcd\.(width|height|density))=/d' "$ANDROID_AVD_HOME/$avd.avd/config.ini"
  printf 'hw.cpu.ncore=%s\nhw.ramSize=%s\nhw.lcd.width=720\nhw.lcd.height=1280\nhw.lcd.density=320\n' "$cores" "$ram" >> "$ANDROID_AVD_HOME/$avd.avd/config.ini"
fi
gpu=swiftshader_indirect
if (( ANDROID_API == 10 )); then
  # A smaller pre-Honeycomb display and software framebuffer for Gingerbread.
  gpu=off
  sed -i -E '/^hw\.(cpu\.ncore|lcd\.(width|height|density))=/d' "$ANDROID_AVD_HOME/$avd.avd/config.ini"
  printf 'hw.cpu.ncore=1\nhw.lcd.width=480\nhw.lcd.height=800\nhw.lcd.density=240\n' >> "$ANDROID_AVD_HOME/$avd.avd/config.ini"
fi

finish() {
  local status=$?
  if ((status != 0)); then
    echo 'Emulator setup or acceptance failed.'
    if [[ -f "$lab/emulator.log" ]]; then
      for token in 'Kernel panic' 'Fatal signal' 'init: starting service' 'Failed to load' 'KVM internal error' 'classic' 'kernel-ranchu' 'unsupported' 'missing a kernel' 'not supported'; do
        if grep -Fq "$token" "$lab/emulator.log"; then echo "Boot log contains $token"; fi
      done
    fi
  fi
  if [[ -n "${emulator_pid:-}" ]]; then kill "$emulator_pid" 2>/dev/null || true; fi
}
trap finish EXIT
adb start-server
emulator -avd "$avd" -port 5554 -accel on -gpu "$gpu" -feature -Vulkan -no-window -no-audio -no-boot-anim -no-snapshot-load -show-kernel >"$lab/emulator.log" 2>&1 &
emulator_pid=$!
serial=emulator-5554
ready=no
for ((i=0;i<100;i++)); do
  kill -0 "$emulator_pid"
  boot=$(timeout 8 adb -s "$serial" shell -n getprop sys.boot_completed </dev/null 2>/dev/null | tr -d '\r' || true)
  if ((i % 12 == 0)); then
    if [[ "$boot" == 1 ]]; then echo "Waiting for PackageManager."
    elif [[ "$(adb -s "$serial" get-state 2>/dev/null || true)" == device ]]; then echo "ADB online, awaiting boot."
    else echo "Waiting for ADB."; fi
  fi
  if [[ "$boot" == 1 ]] && timeout 12 adb -s "$serial" shell -n pm path com.android.settings | grep -q '^package:'; then
    ready=yes
    break
  fi
  sleep 5
done
[[ "$ready" == yes ]]
[[ "$(adb -s "$serial" shell -n getprop ro.build.version.sdk | tr -d '\r')" == "$ANDROID_API" ]]
[[ "$(adb -s "$serial" emu avd name | sed -n '1{s/\r//;p;}')" == "$avd" ]]
echo "Boot complete: API $ANDROID_API, working PackageManager, expected disposable AVD."
if [[ "${OPEN_ADB_TRIAL:-no}" == yes ]]; then verify_open_server; fi

if [[ "$ACCEPTANCE_MODE" == pressure ]]; then
  [[ "$avd" == androbolic-pressure-ci ]]
  if [[ "${RC_TRIAL:-no}" == yes || "${MULTITASK_TRIAL:-no}" == yes ]]; then
    [[ "${GITHUB_ACTIONS:-}" == true ]]
    if [[ "${RC_TRIAL:-no}" == yes ]]; then [[ "$ANDROID_API" == 34 ]]; fi
    adb devices -l | PYTHONPATH=.github python3 -B -c 'import sys, rc_avd; rc_avd.single_transport(sys.stdin.read())'
  fi
  [[ "$(adb -s "$serial" shell -n getprop ro.kernel.qemu | tr -d '\r')" == 1 ]]
  adb -s "$serial" shell -n input keyevent 82
  adb -s "$serial" shell -n input keyevent 3
fi

if (( ANDROID_API == 10 )); then
  # sys.boot_completed can precede a visible Home screen. Exercise the
  # ordinary hardware keys only on this fresh, credential-free AVD.
  [[ "$avd" == androbolic-legacy-ci ]]
  [[ "$(adb -s "$serial" shell -n getprop ro.kernel.qemu | tr -d '\r')" == 1 ]]
  gingerbread_focus() {
    local windows
    windows=$(adb -s "$serial" shell -n dumpsys window | tr -d '\r')
    if grep -Eiq 'mCurrentFocus=.*(Keyguard|LockScreen)' <<<"$windows"; then
      echo "keyguard"
    elif grep -Eiq 'mCurrentFocus=.*launcher' <<<"$windows"; then
      echo "launcher"
    elif grep -Eiq 'mCurrentFocus=.*com\.android\.settings' <<<"$windows"; then
      echo "settings"
    else
      echo "other"
    fi
  }
  echo "Gingerbread focus before setup: $(gingerbread_focus)"
  adb -s "$serial" shell -n input keyevent 82
  adb -s "$serial" shell -n input keyevent 3
  for ((i=0;i<12;i++)); do
    sleep 1
    [[ "$(gingerbread_focus)" != launcher ]] || break
  done
  echo "Gingerbread focus after setup: $(gingerbread_focus)"
  # Put Settings on top so the first Back in REOPEN has a known target.
  adb -s "$serial" shell -n am start -W -n com.android.settings/.Settings >/dev/null
  for ((i=0;i<12;i++)); do
    sleep 1
    [[ "$(gingerbread_focus)" != settings ]] || break
  done
  echo "Gingerbread focus before measurements: $(gingerbread_focus)"
fi

acceptance() {
  local primary=0 catalog=0
  mkdir "$lab/scratch"
  python3 -B -u "$harness" "$ACCEPTANCE_MODE" "$avd" "$lab/scratch" || primary=$?
  if [[ "${CATALOG_TRIAL:-no}" == yes ]]; then
    # Distinct package and files. A failed stage never becomes a passing job.
    bash .github/catalog-avd.sh "$lab" "$avd" || catalog=$?
    echo "Acceptance exit codes: system=$primary catalog=$catalog"
  fi
  (( primary == 0 && catalog == 0 ))
}

if [[ "$ACCEPTANCE_MODE" == legacy || "$ACCEPTANCE_MODE" == inspect ]]; then
  acceptance
  exit
fi

fixture="$lab/fixture"
mkdir -p "$fixture/classes" "$fixture/dex"
cd "$fixture"
bt="$ANDROID_HOME/build-tools/34.0.0"
jar="$ANDROID_HOME/platforms/android-34/android.jar"
if [[ "$ACCEPTANCE_MODE" == pressure ]]; then
  cp "$repo/.github/pressure/AndroidManifest.xml" .
  javac --release 8 -cp "$jar" -d classes "$repo/.github/pressure/Pressure.java"
else
cat > AndroidManifest.xml <<'EOF'
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.androbolic.acceptance" android:versionCode="1" android:versionName="1">
    <uses-sdk android:minSdkVersion="25" android:targetSdkVersion="34" />
    <application android:label="Androbolic Test App" android:allowBackup="false">
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter><action android:name="android.intent.action.MAIN"/><category android:name="android.intent.category.LAUNCHER"/></intent-filter>
        </activity>
    </application>
</manifest>
EOF
cat > MainActivity.java <<'EOF'
package org.androbolic.acceptance;

import android.app.Activity;
import android.animation.Animator;
import android.animation.AnimatorListenerAdapter;
import android.animation.ObjectAnimator;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.widget.TextView;

public final class MainActivity extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        TextView label = new TextView(this);
        label.setText("Androbolic acceptance fixture");
        setContentView(label);
        final int sample = getIntent().getIntExtra("sample", -1);
        final String nonce = getIntent().getStringExtra("nonce");
        if (sample >= 0 && nonce != null && nonce.matches("[0-9a-f]{32}")) {
            label.post(new Runnable() {
                public void run() {
                    ObjectAnimator fade = ObjectAnimator.ofFloat(label, "alpha", 0.1f, 1f);
                    fade.setDuration(1000);
                    fade.addListener(new AnimatorListenerAdapter() {
                        private long start;
                        private boolean cancelled;
                        @Override public void onAnimationCancel(Animator a) {
                            cancelled = true;
                        }
                        @Override public void onAnimationStart(Animator a) {
                            start = SystemClock.elapsedRealtime();
                        }
                        @Override public void onAnimationEnd(Animator a) {
                            if (!cancelled) {
                                long elapsed = SystemClock.elapsedRealtime() - start;
                                Log.i("AndrobolicTime", nonce + "/" + sample + "=" + elapsed);
                            }
                        }
                    });
                    fade.start();
                }
            });
        }
    }
}
EOF
javac --release 8 -cp "$jar" -d classes MainActivity.java
fi
"$bt/d8" --min-api 25 --lib "$jar" --output dex classes/org/androbolic/acceptance/*.class
"$bt/aapt" package -f -M AndroidManifest.xml -I "$jar" -F unsigned.apk
(cd dex && "$bt/aapt" add ../unsigned.apk classes.dex)
"$bt/zipalign" -f 4 unsigned.apk aligned.apk
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Disposable acceptance/' -keyout key.pem -out cert.pem 2>/dev/null
openssl pkcs8 -topk8 -nocrypt -in key.pem -outform DER -out key.pk8
"$bt/apksigner" sign --key key.pk8 --cert cert.pem --out fixture.apk aligned.apk
"$bt/apksigner" verify fixture.apk
if [[ "$ACCEPTANCE_MODE" != pressure ]]; then
  timeout 90 adb -s "$serial" install --no-incremental --no-streaming fixture.apk
fi

cd "$repo"
acceptance
if [[ "${OPEN_ADB_TRIAL:-no}" == yes ]]; then verify_open_server; fi
