# generate_token_server.py
# Run ONCE on server: python generate_token_server.py
# Uses FILE-BASED input (works on Pterodactyl/KataBump where input() fails with EOFError)

# ============================================================
# BOOTSTRAP: fix "No module named 'google'" on Pterodactyl / KataBump
# ============================================================
import sys, os, glob

def _bootstrap_user_site():
    candidates = set()
    try:
        import site
        p = site.getusersitepackages()
        if p:
            candidates.add(p)
    except Exception:
        pass
    for base in [os.path.expanduser('~'), '/home/container']:
        for p in glob.glob(os.path.join(base, '.local/lib/python*/site-packages')):
            candidates.add(p)
        for p in glob.glob(os.path.join(base, '.local/lib/site-packages')):
            candidates.add(p)
    added = []
    for p in sorted(candidates):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)
            added.append(p)
    if added:
        print(f"[bootstrap] Added to sys.path: {added}")

_bootstrap_user_site()
# ============================================================

# Allow http:// for localhost redirect (OAuth lib requirement)
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'
os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'

import json
import time
from google_auth_oauthlib.flow import Flow

SCOPES = ['https://www.googleapis.com/auth/youtube.upload']
REDIRECT_URI = 'http://localhost:8080'

# Files used for input/output
AUTH_URL_FILE        = 'AUTH_URL.txt'        # script writes the Google URL here
REDIRECT_INPUT_FILE  = 'redirect_url.txt'    # YOU create this with the redirect URL
TOKEN_FILE           = 'token.json'

POLL_INTERVAL   = 2          # how often to check for the redirect file (seconds)
TIMEOUT_SECONDS = 10 * 60    # give up after 10 minutes (Google auth codes expire ~10 min)


def main():
    print("=" * 70)
    print(" YouTube OAuth Token Generator (File-Based Input Mode)")
    print("=" * 70)

    if not os.path.exists('client_secrets.json'):
        print("ERROR: client_secrets.json not found in /home/container/")
        print("       Upload your OAuth 'Desktop app' JSON file first.")
        return

    flow = Flow.from_client_secrets_file(
        'client_secrets.json',
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI
    )

    auth_url, _ = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true',
        prompt='consent'
    )

    # Save URL to a file so you can copy it cleanly from the File Manager
    with open(AUTH_URL_FILE, 'w') as f:
        f.write(auth_url)

    print("\nAUTH URL (also saved to AUTH_URL.txt):")
    print("-" * 70)
    print(auth_url)
    print("-" * 70)

    print(f"""
HOW TO FINISH (do these while THIS script is still running):

  1. Open AUTH_URL.txt in your panel's FILE MANAGER (or copy the URL above).
     Open that URL in a browser on any device (phone/PC).

  2. Log in with the Google account that owns your YouTube channel
     and click Allow / Continue.

  3. Browser will redirect to:  http://localhost:8080/?code=...
     The page will FAIL to load — THIS IS NORMAL.

  4. Copy the ENTIRE URL from the browser's address bar
     (starts with http://localhost:8080/?code=...).

  5. In the panel's FILE MANAGER, create a NEW file at:
        /home/container/{REDIRECT_INPUT_FILE}
     Paste the copied URL as its content. SAVE.

  6. This script checks for that file every {POLL_INTERVAL}s and will
     auto-complete once it detects a valid URL.
     Timeout: {TIMEOUT_SECONDS // 60} minutes.

Waiting for {REDIRECT_INPUT_FILE}...
""")

    # Remove any stale redirect file from a previous attempt
    if os.path.exists(REDIRECT_INPUT_FILE):
        try:
            os.remove(REDIRECT_INPUT_FILE)
        except Exception:
            pass

    # Poll for the redirect file
    start = time.time()
    redirect_response = None

    while time.time() - start < TIMEOUT_SECONDS:
        if os.path.exists(REDIRECT_INPUT_FILE):
            time.sleep(1)  # let the file manager finish writing
            try:
                with open(REDIRECT_INPUT_FILE, 'r') as f:
                    content = f.read().strip()
                if content.startswith('http'):
                    redirect_response = content
                    print(f"\nDetected URL in {REDIRECT_INPUT_FILE}.")
                    break
                else:
                    print(f"  Found {REDIRECT_INPUT_FILE} but content doesn't start with 'http'. Waiting...")
            except Exception as e:
                print(f"  Error reading {REDIRECT_INPUT_FILE}: {e}. Retrying...")
        time.sleep(POLL_INTERVAL)

    if not redirect_response:
        print(f"\nTIMEOUT: No valid URL in {REDIRECT_INPUT_FILE} after {TIMEOUT_SECONDS}s.")
        print("        Delete AUTH_URL.txt, re-run this script, and try again faster.")
        return

    print("Exchanging URL for token...")

    try:
        flow.fetch_token(authorization_response=redirect_response)
    except Exception as e:
        print(f"\nFailed to fetch token: {e}")
        print("   Make sure you pasted the FULL redirect URL (including ?code=...).")
        print("   If the code expired (waited > 10 min), re-run this script.")
        return

    creds = flow.credentials

    if not creds.refresh_token:
        print("\nWarning: No refresh_token received from Google.")
        print("   Revoke at https://myaccount.google.com/permissions then re-run.")
        return

    with open(TOKEN_FILE, 'w') as f:
        f.write(creds.to_json())

    # Cleanup input file so a future run starts fresh
    try:
        os.remove(REDIRECT_INPUT_FILE)
    except Exception:
        pass

    print("\n" + "=" * 70)
    print(" SUCCESS! token.json has been created on the server.")
    print(" You can now run main.py — the bot will auto-refresh the token.")
    print("=" * 70)


if __name__ == '__main__':
    main()