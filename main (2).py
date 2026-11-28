# main.py
# Complete Drive -> YouTube Scheduler Bot (Strict Time Edition)
# Usage: python main.py   (starts the bot; leave it running)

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

import io
import json
import time
import datetime

from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

# ============================================================
# CONFIGURATION
# ============================================================
DRIVE_FOLDER_ID = '1zPEY_nv6KLsd_Q4g9o-2Xhh1SthNZDfX'
DOWNLOAD_DIR = './downloads'
UPLOADED_LOG = './uploaded.json'
SCHEDULE_STATE_FILE = './schedule_state.json'

SERVICE_ACCOUNT_FILE = 'credentials.json'
YOUTUBE_TOKEN_FILE = 'token.json'

DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.readonly']
YOUTUBE_SCOPES = ['https://www.googleapis.com/auth/youtube.upload']

YOUTUBE_PRIVACY = 'public'  
YOUTUBE_CATEGORY = '22'  
YOUTUBE_DESCRIPTION = "Uploaded automatically from Google Drive."

# UPLOAD SCHEDULE — Pakistan Standard Time (UTC+5)
SCHEDULE_PKT = [
    (12, 0),   # 12:00 PM
    (16, 0),   # 4:00 PM
    (19, 0),   # 7:00 PM
]

PKT = datetime.timezone(datetime.timedelta(hours=5), name='PKT')
POLL_INTERVAL_SECONDS = 30

# ============================================================
# DRIVE HELPERS
# ============================================================
def get_drive_service():
    creds = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=DRIVE_SCOPES
    )
    return build('drive', 'v3', credentials=creds)

def list_drive_videos(folder_id):
    service = get_drive_service()
    query = f"'{folder_id}' in parents and trashed=false"
    videos = []
    page_token = None
    while True:
        results = service.files().list(
            q=query, fields="nextPageToken, files(id, name, mimeType)",
            pageToken=page_token, pageSize=1000,
        ).execute()
        for item in results.get('files', []):
            if item.get('mimeType', '').startswith('video/'):
                videos.append({'id': item['id'], 'name': item['name']})
        page_token = results.get('nextPageToken')
        if not page_token: break
    return videos

def download_drive_file(file_id, file_name, download_path):
    service = get_drive_service()
    file_path = os.path.join(download_path, file_name)
    request = service.files().get_media(fileId=file_id)
    fh = io.FileIO(file_path, 'wb')
    try:
        downloader = MediaIoBaseDownload(fh, request, chunksize=50 * 1024 * 1024)
        done = False
        while not done:
            status, done = downloader.next_chunk()
            if status:
                pct = int(status.progress() * 100)
                print(f"     ...{pct}%", end='\r')
        size_mb = os.path.getsize(file_path) // (1024 * 1024)
        print(f"     Downloaded ({size_mb} MB)")
    finally:
        fh.close()
    return file_path

# ============================================================
# YOUTUBE HELPERS
# ============================================================
def get_youtube_service():
    if not os.path.exists(YOUTUBE_TOKEN_FILE):
        raise Exception(f"{YOUTUBE_TOKEN_FILE} not found.")
    creds = Credentials.from_authorized_user_file(YOUTUBE_TOKEN_FILE, YOUTUBE_SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            print("   Refreshing expired YouTube token...")
            creds.refresh(Request())
            with open(YOUTUBE_TOKEN_FILE, 'w') as f:
                f.write(creds.to_json())
        else:
            raise Exception("Token is invalid.")
    return build('youtube', 'v3', credentials=creds)

def upload_video(youtube, file_path, title):
    if "#Shorts" not in title and "#shorts" not in title:
        title = f"{title} #Shorts"
    
    description = YOUTUBE_DESCRIPTION
    if "#Shorts" not in description and "#shorts" not in description:
        description += " #Shorts"

    body = {
        'snippet': {'title': title[:100], 'description': description, 'categoryId': YOUTUBE_CATEGORY},
        'status': {'privacyStatus': YOUTUBE_PRIVACY},
    }

    media = MediaFileUpload(file_path, chunksize=-1, resumable=True)
    request = youtube.videos().insert(
        part=','.join(body.keys()), body=body, media_body=media,
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            pct = int(status.progress() * 100)
            print(f"     Uploading... {pct}%", end='\r')

    print(f"     Uploaded! Video ID: {response['id']}")
    return response['id']

# ============================================================
# FILE STATE HELPERS
# ============================================================
def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, 'r') as f: return json.load(f)
        except Exception: pass
    return default

def save_json(path, data):
    with open(path, 'w') as f: json.dump(data, f, indent=2)

def load_uploaded_log(): return load_json(UPLOADED_LOG, {})
def save_uploaded_log(log): save_json(UPLOADED_LOG, log)
def load_schedule_state(): return load_json(SCHEDULE_STATE_FILE, {'date': None, 'done_slots': []})
def save_schedule_state(state): save_json(SCHEDULE_STATE_FILE, state)

# ============================================================
# CORE: UPLOAD ONE VIDEO
# ============================================================
def do_one_upload():
    if not os.path.exists(YOUTUBE_TOKEN_FILE):
        return ('error', f'{YOUTUBE_TOKEN_FILE} missing')

    print("\n🔑 Authenticating with YouTube...")
    try:
        youtube = get_youtube_service()
    except Exception as e:
        return ('error', f'YouTube auth failed: {e}')
    print("   ✅ Authenticated\n")

    if not os.path.exists(DOWNLOAD_DIR):
        os.makedirs(DOWNLOAD_DIR)

    print("📂 Listing Drive folder...")
    try:
        drive_videos = list_drive_videos(DRIVE_FOLDER_ID)
    except Exception as e:
        return ('error', f'Drive list failed: {e}')

    uploaded_log = load_uploaded_log()
    new_videos = [v for v in drive_videos if v['id'] not in uploaded_log]

    if not new_videos:
        return ('no_videos', 'All Drive videos already uploaded')

    video = new_videos[0]
    print(f"🎬 Selected: {video['name']}  ({len(new_videos)} remaining)")
    print(f"   Downloading...")

    file_path = None
    try:
        file_path = download_drive_file(video['id'], video['name'], DOWNLOAD_DIR)
        title = os.path.splitext(video['name'])[0]
        print(f"   Uploading to YouTube as {YOUTUBE_PRIVACY.upper()} Short...")
        video_id = upload_video(youtube, file_path, title)

        uploaded_log[video['id']] = {
            'name': video['name'],
            'youtube_id': video_id,
            'uploaded_at': datetime.datetime.now(PKT).strftime('%Y-%m-%d %H:%M:%S PKT'),
        }
        save_uploaded_log(uploaded_log)
        return ('success', f'Uploaded {video["name"]} -> {video_id}')

    except Exception as e:
        msg = str(e)
        if 'quotaExceeded' in msg or 'quota' in msg.lower():
            return ('quota', f'Quota exceeded: {msg[:200]}')
        return ('error', f'Upload failed: {msg[:300]}')
    finally:
        if file_path and os.path.exists(file_path):
            try: os.remove(file_path)
            except Exception: pass

# ============================================================
# SCHEDULER (STRICT TIME)
# ============================================================
def slot_key(hour, minute):
    return f"{hour:02d}:{minute:02d}"

def pending_slot(state, now):
    today = now.strftime('%Y-%m-%d')

    # Reset state at the start of a new day
    if state.get('date') != today:
        state['date'] = today
        state['done_slots'] = []
        save_schedule_state(state)

    # STRICT CHECK: Only trigger if the current time matches EXACTLY.
    # No catch-up uploads!
    current_time_key = f"{now.hour:02d}:{now.minute:02d}"

    for h, m in SCHEDULE_PKT:
        k = slot_key(h, m)
        if k == current_time_key and k not in state['done_slots']:
            return (h, m, k)
    return None

def next_slot_time(now):
    candidates = []
    for h, m in SCHEDULE_PKT:
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t <= now:
            t = t + datetime.timedelta(days=1)
        candidates.append(t)
    return min(candidates)

def human_delta(td):
    total = int(td.total_seconds())
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h: return f"{h}h {m}m"
    if m: return f"{m}m {s}s"
    return f"{s}s"

def run_scheduler():
    print("=" * 70)
    print("🤖 Drive → YouTube Scheduler Bot (Strict Time)")
    print("=" * 70)
    print(f"Schedule (PKT): " + ", ".join(f"{h:02d}:{m:02d}" for h, m in SCHEDULE_PKT))
    print(f"Privacy: {YOUTUBE_PRIVACY}")
    print("=" * 70)

    while True:
        try:
            now = datetime.datetime.now(PKT)
            state = load_schedule_state()

            pending = pending_slot(state, now)

            if pending:
                h, m, k = pending
                print(f"\n⏰ [{now.strftime('%Y-%m-%d')}] Scheduled slot {k} PKT — starting upload")
                print("-" * 70)

                status, message = do_one_upload()

                if status == 'success':
                    print(f"\n✅ {message}")
                    state['done_slots'].append(k)
                    save_schedule_state(state)
                elif status == 'no_videos':
                    print(f"\nℹ️  {message} — marking slot {k} as done.")
                    state['done_slots'].append(k)
                    save_schedule_state(state)
                elif status == 'quota':
                    print(f"\n⚠️  {message}")
                    print("   Quota exceeded — skipping remaining slots for today.")
                    for h2, m2 in SCHEDULE_PKT:
                        k2 = slot_key(h2, m2)
                        if k2 not in state['done_slots']:
                            state['done_slots'].append(k2)
                    save_schedule_state(state)
                else:
                    print(f"\n❌ {message}")
                    print("   Marking slot done to avoid retry loop.")
                    state['done_slots'].append(k)
                    save_schedule_state(state)

                print("-" * 70)
            else:
                nxt = next_slot_time(now)
                delta = nxt - now
                print(f"💤 {now.strftime('%H:%M:%S')} PKT  |  next upload: "
                      f"{nxt.strftime('%H:%M')} PKT (in {human_delta(delta)})")

            time.sleep(POLL_INTERVAL_SECONDS)

        except KeyboardInterrupt:
            print("\n🛑 Stopped by user.")
            return
        except Exception as e:
            print(f"\n⚠️  Scheduler error: {e}")
            time.sleep(POLL_INTERVAL_SECONDS)

if __name__ == '__main__':
    run_scheduler()