# Fingerprint lock and the installable app

Written for the owner. What it does, how to set it up on a phone, and what to do when it goes wrong.

## What it is
- The console installs as an app (full screen, its own icon). Android Chrome: menu, **Install app**. iPhone Safari: Share, **Add to Home screen**.
- With the **fingerprint lock** on, the app asks for your fingerprint when you open it after being away (you choose: as soon as you leave, 5 minutes, 15 minutes, 1 hour).
- It is a real lock, not a cover. Your phone keeps a private key and checks the fingerprint before it signs; the server keeps only the public key. While a session is locked the server answers **423 locked** to every request except sign-out and unlock, so a stolen cookie alone shows nothing.

## Set it up (once per phone)
1. Open the console in the phone's browser, sign in (password and the second factor as usual).
2. Account security, **Fingerprint lock**: name the phone, **Add this phone's fingerprint** (the phone asks for the fingerprint).
3. Pick the time, **Turn on the lock on this phone**.
4. Install the app (above) and open it from the home screen. It asks for the fingerprint after the time you chose.

The phone needs a fingerprint or screen lock set up, and the page must be on https (it is).

## Good to know
- Signing in again on a phone that has the lock on puts the new session under the lock automatically.
- A session under the lock lives up to 30 days (14 days idle) because the fingerprint, not a short timeout, protects it. A session without the lock still ends after 30 idle minutes (12 hours at most).
- **Five wrong unlocks end the session**: only the password and the second factor start another.
- **Fingerprint stopped working** (new phone, changed fingerprints): on the lock screen choose **Sign out**, sign in with the password, and add the fingerprint again. Remove the old one in Account security.
- **Lost phone**: Account security, remove its fingerprint (this turns the lock off if it was the last one) and end its session under Sessions.
- Removing the last fingerprint turns the lock off on every session of that person, so nobody is left stuck behind it.
- The lock does not replace the password and the second factor; it replaces having to type them every time.

## What it does not do
- It does not lock the phone itself or other apps. It protects this console.
- It cannot be tested without a real phone sensor: the server's checks are tested with a software authenticator (tests/integration/portal/test_app_lock.py), the first real fingerprint is the live test.

## For developers
- Server: `algo/portal/passkeys.py` (WebAuthn via the `webauthn` library), session lock in `algo/portal/sessions.py`, routes in `algo/api/auth_routes.py` (`/api/auth/lock`, `/unlock`, `/passkeys`), enforcement in `algo/api/security.py` (`LOCKED_OK`), migration 124.
- The passkey is bound to `ALGO_PUBLIC_URL` (the site's domain): a wrong value there makes every registration fail.
- Browser: `frontend/lib/webauthn.ts`, `frontend/lib/appLock.ts`, `components/security/*`, the app files in `public/` and `app/manifest.ts`. The service worker (`public/sw.js`) caches only build files and icons, never the API or pages.
