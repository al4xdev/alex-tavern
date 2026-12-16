# Android package

The Android shell embeds the canonical FastAPI application with Chaquopy and
serves the normal frontend from `http://127.0.0.1:8889/`. It does not maintain
an Android-specific backend or frontend copy: Gradle stages the repository's
`backend_logic/`, `backend_frontend/` and bundled `plugins/` catalog, and
`android_runner.start_server` runs the same plugin boot and server entry as
`backend_frontend.http.boot`. There is no supervisor process on Android; a
plugin restart goes through `RestartActivity` (`android-bridge.js`), and a
plugin blamed at boot is excluded on the next app launch.

**Current blocker.** The rebuilt HTTP layer requires pydantic 2, whose
`pydantic-core` is native; no Android cp314 wheel was available from the
Chaquopy repository or PyPI when the packaging was retargeted, so the Chaquopy
pip step fails until one exists or the HTTP DTOs stop depending on it.

## Reproducible local build

The original repository's `android-apk-lab` helper (not reconstructed here)
builds the toolchain image from `Dockerfile.build`, installs the Android SDK
(platform 36, build-tools 36.0.0) under the ignored `.ci-cd/android/.local/`
directory and runs `gradle assembleDebug bundleDebug` in that image with
`.ci-cd/android` as the working directory. It produces both:

- `.ci-cd/android/app/build/outputs/apk/debug/app-debug.apk`
- `.ci-cd/android/app/build/outputs/bundle/debug/app-debug.aab`

The current matrix is compile/target SDK 36, min SDK 24, AGP 9.2.1, Gradle
9.4.1, JDK 17, Chaquopy 17 and Python 3.14. The debug package contains
`arm64-v8a` and `x86_64`.

## Finite background runtime lease

`MainActivity.onPause` starts `RuntimeLeaseService` while the Activity is still
foreground-eligible. The same-process foreground `shortService` raises the
importance of the existing Chaquopy/Uvicorn process while a user-visible call
finishes. It is not the backend owner, is `START_NOT_STICKY`, does not start at
boot and does not request a battery-optimization exemption.

The lease:

- stops when the Activity resumes;
- stops itself after 120 seconds;
- implements Android's `shortService` timeout callback;
- uses a low-importance, silent notification;
- serializes a quick pause/resume stop through `onStartCommand`, so every
  foreground-service start satisfies Android's `startForeground` contract.

The first 120 seconds have the foreground-service process-priority contract.
Any survival after the lease expires is ordinary Android cached-process
behavior and is deliberately not guaranteed.

## Physical smoke

With exactly one authorized device connected, the original repository's
`android-apk-lab` `adb-smoke.sh` helper (not reconstructed here) installs with `adb install -r`, launches with the real
MAIN/LAUNCHER intent, forwards port 8889, checks `/health` and `/version`, and
captures the PID, package state, bootstrap log and a screenshot. `/version`
reports `{commit, debug}`: the build commit comes from `backend_frontend/version.txt`, which Gradle
writes from `GITHUB_SHA` when staging (an APK has no `.git`).

Release publication still requires the owner's durable upload key, Play App
Signing setup, store metadata, policy declarations and track testing.
