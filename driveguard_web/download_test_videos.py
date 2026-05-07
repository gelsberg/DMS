"""
Download free test videos for DriveGuard AI — one per detection scenario.
Run: driveguard_env/bin/python download_test_videos.py
"""
import subprocess
import os

OUTPUT_DIR = os.path.join("static", "uploads")
os.makedirs(OUTPUT_DIR, exist_ok=True)

YT_DLP = os.path.join("driveguard_env", "bin", "yt-dlp")

# One YouTube video per scenario — chosen for clear face visibility
VIDEOS = [
    {
        "name":     "yawning_test.mp4",
        "url":      "https://www.youtube.com/watch?v=nv2wQvn6Wxc",
        "scenario": "Yawning Detected",
        "tip":      "Compilation of people yawning — triggers yawn detection",
    },
    {
        "name":     "drowsy_test.mp4",
        "url":      "https://www.youtube.com/watch?v=zWDpeDIVLEc",
        "scenario": "Drowsy / Eyes Closed",
        "tip":      "Drowsy driving simulation — eyes visibly closing",
    },
    {
        "name":     "phone_test.mp4",
        "url":      "https://www.youtube.com/watch?v=LDTj3zgaLpo",
        "scenario": "Phone Usage Detected",
        "tip":      "Stock footage of person holding phone near face",
    },
    {
        "name":     "lookaway_test.mp4",
        "url":      "https://www.youtube.com/watch?v=WBmLk5lYmyk",
        "scenario": "Looking Away",
        "tip":      "Smart Eye DMS demo — driver looking left/right",
    },
    {
        "name":     "focused_test.mp4",
        "url":      "https://www.youtube.com/watch?v=NGFXe7HkxCQ",
        "scenario": "Focused (Normal Baseline)",
        "tip":      "Alert driver looking forward — baseline focused state",
    },
]

def download(video):
    out_path = os.path.join(OUTPUT_DIR, video["name"])
    if os.path.exists(out_path):
        size_mb = os.path.getsize(out_path) / 1_000_000
        print(f"  [skip]  {video['name']}  ({size_mb:.1f} MB — already exists)")
        return True

    print(f"  Downloading: {video['scenario']}")
    print(f"  Tip: {video['tip']}")
    cmd = [
        YT_DLP,
        "--no-playlist",
        "-f", "mp4[height<=480]/best[height<=480]/best",
        "-o", out_path,
        "--no-warnings",
        "--no-part",
        video["url"],
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if os.path.exists(out_path):
        size_mb = os.path.getsize(out_path) / 1_000_000
        print(f"  [ok]    {video['name']}  ({size_mb:.1f} MB)\n")
        return True
    else:
        print(f"  [fail]  {video['name']}")
        if result.stderr:
            lines = [l for l in result.stderr.strip().splitlines() if l.strip()]
            print(f"          {lines[-1][:120]}\n")
        return False

if __name__ == "__main__":
    print("\nDriveGuard AI — Test Video Downloader")
    print(f"Saving to: {os.path.abspath(OUTPUT_DIR)}\n")

    ok = fail = 0
    for v in VIDEOS:
        if download(v):
            ok += 1
        else:
            fail += 1

    print(f"Done: {ok} downloaded, {fail} failed")
    if ok:
        print(f"Load any video from the Upload option on the Select page.")
    print()
