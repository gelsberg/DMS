from flask import Flask, render_template, Response, stream_with_context, request, jsonify
import cv2
import mediapipe as mp
import numpy as np
import math
import time
import threading
import os
import json
import random
import subprocess
from collections import deque
from datetime import datetime

try:
    import pygame
    pygame.mixer.init()
    def playsound(path):
        try:
            sound = pygame.mixer.Sound(path)
            sound.play()
            while pygame.mixer.get_busy():
                pygame.time.wait(10)
        except Exception as e:
            print(f"Audio error: {e}")
except ImportError:
    print("Warning: 'pygame' library not found. Audio alerts will be disabled.")
    def playsound(path):
        print(f"Alert: Playing sound {path}")
    
import socket

app = Flask(__name__)

# --- VIDEO SOURCE ---
video_path = None  # None = webcam, string = path to uploaded video file
UPLOAD_DIR = os.path.join("static", "uploads")
LOG_DIR = os.path.join("static", "logs")
detection_logs = []

# --- CONFIGURATION AND CONSTANTS ---

# Initialize MediaPipe
mp_face = mp.solutions.face_mesh
mp_drawing = mp.solutions.drawing_utils
face_mesh = mp_face.FaceMesh(refine_landmarks=True, max_num_faces=1)

# Global State
driver_status = "Initializing..."
driver_score = 1000
emergency_rating = 0          # NEW: Emergency Rating (0-100)
last_alert_time = 0
last_emergency_alert_time = 0 # NEW: Cooldown for emergency call

alert_cooldown = 15.0
last_reward_time = time.time() 
REWARD_INTERVAL = 60 # seconds
STANDARD_PENALTY = 25
MIN_SCORE = 10 

NEON_BLUE_COLOR = (255, 191, 0) # BGR
EMERGENCY_RED_COLOR = (0, 0, 255)
EMERGENCY_ORANGE_COLOR = (0, 165, 255)

AUDIO_DIR = "static/audio"

EAR_THRESHOLD = 0.23
MOUTH_YAWN_THRESHOLD = 0.08     
DISTRACTION_PERSISTENCE_TIME = 2.0
EYE_CLOSED_ALERT_TIME = 3.0 

# Emergency Configuration (NEW)
EMERGENCY_RATING_MAX = 100
EMERGENCY_THRESHOLD = 90
EMERGENCY_DECREASE_RATE = 0.5   # Decay rate per frame
EMERGENCY_INCREASE_ON_ALERT = 5 # Increase for each standard distraction
EMERGENCY_FATAL_INCREASE = 15   # Larger increase for 'Eyes Closed' or 'No Face'
EMERGENCY_COOLDOWN = 300      # 5 minutes

RIGHT_EYE_INDICES = [33, 160, 158, 133, 153, 144]
LEFT_EYE_INDICES = [362, 385, 387, 263, 373, 380]
MOUTH_TOP_INDEX = 13
MOUTH_BOTTOM_INDEX = 14


# --- AUDIO AND UTILITY FUNCTIONS ---

# Varied voice messages per detection status — rotates so alerts never repeat back-to-back
ALERT_MESSAGES = {
    "Drowsy / Eyes Closed": [
        "Hey, I noticed your eyes closing. Let's find a safe spot to rest soon, okay?",
        "Your eyes are getting heavy. I care about you — please pull over when you can.",
        "Looks like you're really tired. Your safety matters, let's take a short break.",
        "I can see you're struggling to stay awake. A quick rest will do wonders, I promise.",
    ],
    "Yawning Detected": [
        "You've been yawning — your body is asking for rest. Let's plan a break soon.",
        "That's a big yawn! It's okay to stop and recharge. You'll feel so much better.",
        "Looks like you're getting a little tired. How about a short stop to stretch?",
        "I noticed some yawning. Take it easy and find a good time to rest up.",
    ],
    "Looking Away": [
        "Hey, eyes back on the road — I want to keep you safe out there.",
        "Just a gentle nudge — you've been looking away. Let's stay focused together.",
        "Road ahead needs your attention. I've got your back, let's stay alert.",
        "I noticed you looking away for a bit. The road needs you right now.",
    ],
    "Face Not Detected": [
        "I can't quite see you — are you doing okay? Try to sit up straight for me.",
        "Hmm, I lost sight of you for a moment. Can you adjust your position a little?",
        "I'm having trouble seeing you. Make sure you're sitting comfortably in view.",
    ],
    "Unresponsive Driver": [
        "I'm really worried — you haven't moved in a while. Are you okay? Please respond.",
        "Something seems wrong. I'm here with you — please try to react if you can hear this.",
        "I can't detect any movement. Your safety is my top priority. Please pull over now.",
    ],
}

_last_message_per_status = {}

def trigger_vibration_hardware(duration=0.5):
    pass

def save_log_frame(status, frame):
    global detection_logs
    os.makedirs(LOG_DIR, exist_ok=True)
    ts = datetime.now()
    filename = f"log_{ts.strftime('%Y%m%d_%H%M%S_%f')}.jpg"
    filepath = os.path.join(LOG_DIR, filename)
    cv2.imwrite(filepath, frame)
    detection_logs.append({
        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ts.strftime("%Y-%m-%d"),
        "time": ts.strftime("%H:%M:%S"),
        "status": status,
        "image": f"logs/{filename}",
    })
    if len(detection_logs) > 100:
        old = detection_logs.pop(0)
        old_path = os.path.join("static", old["image"])
        try:
            if os.path.exists(old_path):
                os.remove(old_path)
        except Exception:
            pass

def play_alert_sequence(status, is_vibration_alert=False, frame=None):
    global last_alert_time
    current_time = time.time()

    if current_time - last_alert_time < alert_cooldown:
        return False

    messages = ALERT_MESSAGES.get(status, [])
    if messages:
        last_msg = _last_message_per_status.get(status)
        choices = [m for m in messages if m != last_msg] or messages
        msg = random.choice(choices)
        _last_message_per_status[status] = msg

        def speak():
            try:
                subprocess.run(["say", "-r", "175", msg],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

        threading.Thread(target=speak, daemon=True).start()

    if frame is not None:
        save_log_frame(status, frame)

    if is_vibration_alert:
        trigger_vibration_hardware()

    last_alert_time = current_time
    return True

def eye_aspect_ratio(eye_points):
    p2_minus_p6 = math.dist(eye_points[1], eye_points[5])
    p3_minus_p5 = math.dist(eye_points[2], eye_points[4])
    p1_minus_p4 = math.dist(eye_points[0], eye_points[3])
    ear = (p2_minus_p6 + p3_minus_p5) / (2.0 * p1_minus_p4)
    return ear

# --- EMERGENCY FUNCTIONS (NEW) ---

def call_emergency_services():
    """PLACEHOLDER: In a real-world app, this would use a VoIP/Twilio API to call 911."""
    print("🚨🚨 EMERGENCY ALERT: Calling 911/Emergency Services! 🚨🚨")
    # Real-world API call goes here

def notify_emergency_contacts(contacts):
    """PLACEHOLDER: In a real-world app, this would use an API (e.g., Twilio/SendGrid) to notify contacts."""
    print(f"🚨🚨 EMERGENCY ALERT: Notifying contacts: {', '.join(contacts)} 🚨🚨")
    # Real-world API call goes here

def trigger_emergency_alert():
    global last_emergency_alert_time, emergency_rating
    current_time = time.time()
    
    if current_time - last_emergency_alert_time >= EMERGENCY_COOLDOWN:
        
        print("\n" + "="*50)
        print(f"!!! CRITICAL EMERGENCY TRIGGERED at {time.ctime()} !!!")
        print("="*50 + "\n")

        # 1. Play a loud, distinct alarm (Assumes 'emergency_alarm.mp3' exists)
        threading.Thread(target=lambda: playsound(os.path.join(AUDIO_DIR, "emergency_alarm.mp3")), daemon=True).start()
        
        # 2. Call 911 (placeholder)
        call_emergency_services()
        
        # 3. Notify contacts (placeholder)
        emergency_contacts = ["Mom", "Wife"] 
        notify_emergency_contacts(emergency_contacts)
        
        last_emergency_alert_time = current_time
        # Reset rating briefly to avoid immediate re-trigger right after the alert
        emergency_rating = EMERGENCY_THRESHOLD - 10 
        return True
    return False

# --- CAMERA INITIALIZATION ---

class VideoCamera:
    def __init__(self):
        self.video = self.get_camera()
        (self.grabbed, self.frame) = self.video.read() if self.video else (False, None)
        self.started = False
        self.read_lock = threading.Lock()

    def get_camera(self):
        global video_path
        if video_path is not None:
            cap = cv2.VideoCapture(video_path)
            if cap.isOpened():
                print(f"Opened video file: {video_path}")
                return cap
            print(f"Error: Could not open video file: {video_path}")
            return None
        for i in range(3):
            cap = cv2.VideoCapture(i)
            if cap.isOpened():
                print(f"Successfully opened camera at index {i}")
                return cap
            cap.release()
        print("Error: Failed to open any camera device.")
        return None

    def start(self):
        if self.started:
            return self
        self.started = True
        self.thread = threading.Thread(target=self.update, args=())
        self.thread.daemon = True
        self.thread.start()
        return self

    def update(self):
        global video_path
        while self.started:
            (grabbed, frame) = self.video.read()
            if not grabbed and video_path is not None:
                self.video.set(cv2.CAP_PROP_POS_FRAMES, 0)
                (grabbed, frame) = self.video.read()
            with self.read_lock:
                self.grabbed = grabbed
                self.frame = frame
            if video_path is not None:
                fps = self.video.get(cv2.CAP_PROP_FPS) or 30
                time.sleep(1.0 / fps)

    def read(self):
        with self.read_lock:
            if self.frame is None:
                return False, None
            frame = self.frame.copy()
            grabbed = self.grabbed
        return grabbed, frame

    def release(self):
        self.started = False
        if self.video:
            self.video.release()

    def restart(self):
        self.started = False
        time.sleep(0.15)
        if self.video:
            self.video.release()
        self.video = self.get_camera()
        (self.grabbed, self.frame) = self.video.read() if self.video else (False, None)
        if self.video:
            self.start()

camera_manager = VideoCamera()
if camera_manager.video:
    camera_manager.start()

# --- VIDEO PROCESSING AND STREAMING ---

def generate_frames():
    global driver_status, driver_score, last_reward_time, emergency_rating, last_emergency_alert_time
    
    if camera_manager.video is None:
        driver_status = "Camera Initialization Failed"
        h_def, w_def = 480, 640
        placeholder = np.zeros((h_def, w_def, 3), dtype=np.uint8)
        cv2.putText(placeholder, "CAMERA FAILED (Check Permissions/Device)", (w_def//10, h_def//2), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        while True:
            ret, buffer = cv2.imencode('.jpg', placeholder, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
            if ret:
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
            time.sleep(1)
        return

    eye_closed_start = None
    yawn_start_time = None
    face_lost_start = None
    
    # NEW: Movement and Looking Away detection
    looking_away_start = None
    no_movement_start = None
    head_movement_history = deque(maxlen=100) # History for unresponsive check
    
    MOVEMENT_STDEV_THRESHOLD = 0.002 # Threshold for "no movement"
    NO_MOVEMENT_TIME = 10.0    # 10 seconds of no movement
    LOOKING_AWAY_TIME = 5.0    # 5 seconds looking away
    
    drawing_spec = mp_drawing.DrawingSpec(thickness=1, circle_radius=1, color=NEON_BLUE_COLOR)

    frame_count = 0
    process_every_n_frames = 2  # Optimization: Skip every other frame for AI processing

    while True:
        success, frame = camera_manager.read()
        if not success:
            time.sleep(0.01)
            continue

        current_time = time.time()
        frame_count += 1

        if video_path is None:
            frame = cv2.flip(frame, 1)
        h, w, _ = frame.shape

        # Only run AI processing every N frames to save CPU
        if frame_count % process_every_n_frames == 0:
            small_frame = cv2.resize(frame, (320, 240))
            rgb = cv2.cvtColor(small_frame, cv2.COLOR_BGR2RGB)

            face_result = face_mesh.process(rgb)
            
            current_frame_status = "Focused"
            alert_triggered = False
            vibration_needed = False
            emergency_rating_increase = 0 
            face_center_x, face_center_y, face_box_size = 0.5, 0.5, 0.2

            if face_result.multi_face_landmarks:
                landmarks = face_result.multi_face_landmarks[0].landmark
                
                mp_drawing.draw_landmarks(
                    frame,
                    face_result.multi_face_landmarks[0],
                    mp_face.FACEMESH_TESSELATION,
                    drawing_spec,
                    drawing_spec)
                
                xs = [lm.x for lm in landmarks]
                ys = [lm.y for lm in landmarks]
                min_x, max_x = min(xs), max(xs)
                min_y, max_y = min(ys), max(ys)
                face_center_x = (min_x + max_x) / 2
                face_center_y = (min_y + max_y) / 2
                face_box_size = max(max_x - min_x, max_y - min_y) if (max_x - min_x) > 0 else 0.2

                # --- UNRESPONSIVE DRIVER CHECK (No Movement) ---
                head_movement_history.append((face_center_x, face_center_y))
                if len(head_movement_history) == 100:
                    arr = np.array(head_movement_history)
                    stdev = np.std(arr, axis=0)
                    if np.all(stdev < MOVEMENT_STDEV_THRESHOLD):
                        if no_movement_start is None:
                            no_movement_start = current_time
                        elif current_time - no_movement_start > NO_MOVEMENT_TIME:
                            current_frame_status = "Unresponsive Driver"
                            emergency_rating_increase = EMERGENCY_FATAL_INCREASE
                    else:
                        no_movement_start = None
                
                # --- LOOKING AWAY CHECK (Head Yaw/Pitch) ---
                # Simple heuristic: Nose vs Eye corners
                nose_tip = landmarks[1]
                left_eye_outer = landmarks[33]
                right_eye_outer = landmarks[263]
                
                dist_l = math.dist([nose_tip.x, nose_tip.y], [left_eye_outer.x, left_eye_outer.y])
                dist_r = math.dist([nose_tip.x, nose_tip.y], [right_eye_outer.x, right_eye_outer.y])
                
                yaw_ratio = dist_l / dist_r if dist_r > 0 else 1.0
                
                if yaw_ratio < 0.45 or yaw_ratio > 2.2: # Looking far left or right
                    if looking_away_start is None:
                        looking_away_start = current_time
                    elif current_time - looking_away_start > LOOKING_AWAY_TIME:
                        current_frame_status = "Looking Away"
                        emergency_rating_increase = EMERGENCY_INCREASE_ON_ALERT
                else:
                    looking_away_start = None

                # EAR logic
                right_eye_points = [(landmarks[i].x, landmarks[i].y) for i in RIGHT_EYE_INDICES]
                left_eye_points = [(landmarks[i].x, landmarks[i].y) for i in LEFT_EYE_INDICES]
                ear = (eye_aspect_ratio(right_eye_points) + eye_aspect_ratio(left_eye_points)) / 2.0

                # --- DROWSINESS/FATIGUE CHECK ---
                if ear < EAR_THRESHOLD:
                    if eye_closed_start is None:
                        eye_closed_start = current_time
                    elif current_time - eye_closed_start > EYE_CLOSED_ALERT_TIME:
                        current_frame_status = "Drowsy / Eyes Closed"
                        vibration_needed = True
                        emergency_rating_increase = EMERGENCY_FATAL_INCREASE 
                else:
                    eye_closed_start = None

                # --- YAWNING CHECK ---
                mouth_top = landmarks[MOUTH_TOP_INDEX]
                mouth_bottom = landmarks[MOUTH_BOTTOM_INDEX]
                mouth_dist = abs(mouth_top.y - mouth_bottom.y)

                if mouth_dist > MOUTH_YAWN_THRESHOLD:
                    if yawn_start_time is None:
                        yawn_start_time = current_time
                    elif current_time - yawn_start_time > DISTRACTION_PERSISTENCE_TIME:
                        if current_frame_status == "Focused":
                            current_frame_status = "Yawning Detected"
                        emergency_rating_increase = max(emergency_rating_increase, EMERGENCY_INCREASE_ON_ALERT)
                        yawn_start_time = current_time 
                else:
                    yawn_start_time = None
                    


            # --- FACE LOST CHECK ---
            if not face_result.multi_face_landmarks:
                if face_lost_start is None:
                    face_lost_start = current_time
                elif current_time - face_lost_start > DISTRACTION_PERSISTENCE_TIME:
                    current_frame_status = "Face Not Detected"
                    emergency_rating_increase = EMERGENCY_FATAL_INCREASE 
            else:
                face_lost_start = None
                
            # --- EMERGENCY RATING LOGIC ---
            emergency_rating = max(0, emergency_rating - EMERGENCY_DECREASE_RATE) 
            emergency_rating = min(EMERGENCY_RATING_MAX, emergency_rating + emergency_rating_increase)
            
            if emergency_rating >= EMERGENCY_THRESHOLD:
                trigger_emergency_alert() 
                
            # --- STANDARD ALERT LOGIC ---
            if current_frame_status != "Focused":
                if play_alert_sequence(current_frame_status, is_vibration_alert=vibration_needed, frame=frame):
                    driver_score = max(MIN_SCORE, driver_score - STANDARD_PENALTY)
                    alert_triggered = True

            if current_frame_status == "Focused":
                if current_time - last_reward_time >= REWARD_INTERVAL:
                    driver_score = min(1000, driver_score + 1)
                    last_reward_time = current_time
            
            driver_score = max(MIN_SCORE, driver_score)
            if alert_triggered:
                driver_status = current_frame_status
            elif (current_time - last_alert_time) >= alert_cooldown:
                driver_status = current_frame_status

        
        # Optimization: Lower JPEG quality slightly for faster transfer
        ret, buffer = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')

# --- FLASK ROUTES ---

@app.route('/')
def landing():
    return render_template('landing.html')

@app.route('/select')
def select():
    return render_template('select.html')

@app.route('/app')
def index():
    return render_template('index.html')

@app.route('/video_feed')
def video_feed():
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/status_stream')
def status_stream():
    def event_stream():
        last_status = None
        last_score = None
        last_emergency = None
        while True:
            global driver_status, driver_score, emergency_rating
            current_score = int(driver_score)
            current_emergency = int(emergency_rating)
            vibrate_flag = "VIBRATE" if "Drowsy" in driver_status or "Yawning" in driver_status else ""
            
            current_data = {
                "status": driver_status, 
                "score": current_score, 
                "vibrate": vibrate_flag,
                "emergency_rating": current_emergency # NEW
            }
            
            if current_data["status"] != last_status or current_data["score"] != last_score or current_data["emergency_rating"] != last_emergency:
                yield f"data: {json.dumps(current_data)}\n\n"
                last_status = current_data["status"]
                last_score = current_data["score"]
                last_emergency = current_data["emergency_rating"]
            time.sleep(0.5)
            
    return Response(stream_with_context(event_stream()), content_type='text/event-stream')

@app.route('/upload_video', methods=['POST'])
def upload_video():
    global video_path
    files = request.files.getlist('video')
    if not files or all(f.filename == '' for f in files):
        return jsonify({'error': 'No files provided'}), 400
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    uploaded = []
    last_filepath = None
    for f in files:
        if f.filename:
            filepath = os.path.join(UPLOAD_DIR, f.filename)
            f.save(filepath)
            uploaded.append(f.filename)
            last_filepath = filepath
    if last_filepath:
        video_path = last_filepath
        last_alert_time = 0
        camera_manager.restart()
    return jsonify({'status': 'ok', 'uploaded': uploaded, 'active': os.path.basename(last_filepath) if last_filepath else ''})

@app.route('/switch_video', methods=['POST'])
def switch_video():
    global video_path, last_alert_time
    data = request.get_json(silent=True) or {}
    filename = data.get('filename')
    if not filename:
        return jsonify({'error': 'No filename'}), 400
    filepath = os.path.join(UPLOAD_DIR, filename)
    if not os.path.exists(filepath):
        return jsonify({'error': 'File not found'}), 404
    video_path = filepath
    last_alert_time = 0
    camera_manager.restart()
    return jsonify({'status': 'ok', 'filename': filename})

@app.route('/videos')
def list_videos():
    files = []
    if os.path.exists(UPLOAD_DIR):
        for f in sorted(os.listdir(UPLOAD_DIR)):
            if f.lower().endswith(('.mp4', '.avi', '.mov', '.mkv')):
                files.append(f)
    current = os.path.basename(video_path) if video_path else None
    return jsonify({'files': files, 'current': current})

@app.route('/use_webcam', methods=['POST'])
def use_webcam():
    global video_path, last_alert_time
    video_path = None
    last_alert_time = 0
    camera_manager.restart()
    return jsonify({'status': 'ok'})

@app.route('/logs')
def logs_page():
    return render_template('logs.html')

@app.route('/api/logs')
def api_logs():
    return jsonify({'logs': list(reversed(detection_logs))})

@app.route('/api/logs/clear', methods=['POST'])
def clear_logs():
    global detection_logs
    for entry in detection_logs:
        path = os.path.join("static", entry["image"])
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
    detection_logs = []
    return jsonify({'status': 'ok'})

# --- APPLICATION STARTUP ---

if __name__ == '__main__':
    port = 5000
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                # Set a timeout for connect_ex
                s.settimeout(0.1) 
                if s.connect_ex(('127.0.0.1', port)) != 0:
                    break
            port += 1
        except socket.error:
            port += 1
    
    # Create the audio directory if it doesn't exist (needed for playsound)
    if not os.path.exists(AUDIO_DIR):
        os.makedirs(AUDIO_DIR)
        print(f"Created directory: {AUDIO_DIR}. Please place your audio files here (beep.wav, drowsy.mp3, emergency_alarm.mp3, etc.).")
        
    print(f"🚗 Running DriveGuard AI on port {port}")
    app.run(debug=True, host="0.0.0.0", port=port, use_reloader=False)