from flask import Flask, render_template, Response, stream_with_context
import cv2
import mediapipe as mp
import numpy as np
import math
import time
import threading
import os
import json
from collections import deque

# NOTE: The playsound dependency is complex for deployment. 
# We keep the function but it assumes 'playsound' is installed and working.
try:
    from playsound import playsound
except ImportError:
    print("Warning: 'playsound' library not found. Audio alerts will be disabled.")
    def playsound(path):
        print(f"Alert: Playing sound {path}")
    
import socket

app = Flask(__name__)

# --- CONFIGURATION AND CONSTANTS ---

# Initialize MediaPipe
mp_face = mp.solutions.face_mesh
mp_hands = mp.solutions.hands
mp_drawing = mp.solutions.drawing_utils
face_mesh = mp_face.FaceMesh(refine_landmarks=True, max_num_faces=1)
hands = mp_hands.Hands(max_num_hands=1, min_detection_confidence=0.6)

# Global State
driver_status = "Initializing..."
driver_score = 1000
emergency_rating = 0          # NEW: Emergency Rating (0-100)
last_alert_time = 0
last_emergency_alert_time = 0 # NEW: Cooldown for emergency call

alert_cooldown = 5.0 
last_reward_time = time.time() 
REWARD_INTERVAL = 60 # seconds
STANDARD_PENALTY = 25
MIN_SCORE = 10 

NEON_BLUE_COLOR = (255, 191, 0) # BGR
EMERGENCY_RED_COLOR = (0, 0, 255)
EMERGENCY_ORANGE_COLOR = (0, 165, 255)

AUDIO_DIR = "static/audio"

EAR_THRESHOLD = 0.23
MOUTH_TALKING_THRESHOLD = 0.04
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

HAND_WRIST_INDEX = 0
HAND_INDEX_TIP_INDEX = 8
HAND_THUMB_TIP_INDEX = 4
HAND_MIDDLE_FINGER_BASE = 9 

THUMB_INDEX_GRIP_THRESHOLD = 0.15 
PROXIMITY_THRESHOLD_NORM = 1.0 

MOUTH_HISTORY_SECONDS = 1.0
MOUTH_FPS_ESTIMATE = 10
MOUTH_HISTORY_LEN = int(MOUTH_HISTORY_SECONDS * MOUTH_FPS_ESTIMATE)
TALKING_VARIANCE_THRESHOLD_PHONE = 0.00025  
TALKING_MEAN_THRESHOLD_PHONE = 0.02         

# --- AUDIO AND UTILITY FUNCTIONS ---

def trigger_vibration_hardware(duration=0.5):
    """Placeholder for external vibration hardware trigger."""
    pass 

def play_alert_sequence(beep_file, voice_file, is_vibration_alert=False):
    global last_alert_time
    current_time = time.time()
    
    if current_time - last_alert_time >= alert_cooldown:
        
        def play_sequence():
            beep_path = os.path.join(AUDIO_DIR, beep_file)
            voice_path = os.path.join(AUDIO_DIR, voice_file)
            
            if os.path.exists(beep_path):
                threading.Thread(target=lambda: playsound(beep_path), daemon=True).start()
                time.sleep(0.3) 
            if os.path.exists(voice_path):
                threading.Thread(target=lambda: playsound(voice_path), daemon=True).start()
        
        threading.Thread(target=play_sequence, daemon=True).start()
        
        if is_vibration_alert:
            trigger_vibration_hardware()

        last_alert_time = current_time 
        return True 
    
    return False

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

def get_camera():
    for i in range(3):
        cap = cv2.VideoCapture(i)
        if cap.isOpened():
            print(f"Successfully opened camera at index {i}")
            return cap
        cap.release()
    print("Error: Failed to open any camera device.")
    return None

camera = get_camera()

# --- VIDEO PROCESSING AND STREAMING ---

def generate_frames():
    global driver_status, driver_score, last_reward_time, camera, emergency_rating, last_emergency_alert_time
    
    if camera is None or not camera.isOpened():
        driver_status = "🔴 Camera Initialization Failed"
        h_def, w_def = 480, 640
        placeholder = np.zeros((h_def, w_def, 3), dtype=np.uint8)
        cv2.putText(placeholder, "CAMERA FAILED (Check Permissions/Device)", (w_def//10, h_def//2), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        while True:
            ret, buffer = cv2.imencode('.jpg', placeholder)
            if ret:
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
            time.sleep(1)
        return

    eye_closed_start = None
    mouth_open_start = None
    yawn_start_time = None
    face_lost_start = None
    phone_usage_start = None
    mouth_history = deque(maxlen=MOUTH_HISTORY_LEN)
    drawing_spec = mp_drawing.DrawingSpec(thickness=1, circle_radius=1, color=NEON_BLUE_COLOR)

    while True:
        success, frame = camera.read()
        current_time = time.time()
        
        if not success:
            driver_status = "🔴 Camera Disconnected"
            camera.release()
            camera = get_camera()
            if camera is None or not camera.isOpened():
                break
            continue

        frame = cv2.flip(frame, 1)
        h, w, _ = frame.shape
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

        face_result = face_mesh.process(rgb)
        hand_result = hands.process(rgb)
        
        current_frame_status = "🟢 Focused"
        alert_triggered = False
        vibration_needed = False
        emergency_rating_increase = 0 # NEW: Initialize increase for this frame
        face_center_x, face_center_y, face_box_size = 0.5, 0.5, 0.5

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
            face_box_size = max(max_x - min_x, max_y - min_y) if (max_x - min_x) > 0 else 0.5

            right_eye_points = [(int(landmarks[i].x * w), int(landmarks[i].y * h)) for i in RIGHT_EYE_INDICES]
            left_eye_points = [(int(landmarks[i].x * w), int(landmarks[i].y * h)) for i in LEFT_EYE_INDICES]
            ear = (eye_aspect_ratio(right_eye_points) + eye_aspect_ratio(left_eye_points)) / 2.0

            # --- DROWSINESS/FATIGUE CHECK ---
            if ear < EAR_THRESHOLD:
                if eye_closed_start is None:
                    eye_closed_start = current_time
                elif current_time - eye_closed_start > EYE_CLOSED_ALERT_TIME:
                    current_frame_status = "⚠️ Drowsy / Eyes Closed"
                    vibration_needed = True
                    emergency_rating_increase = EMERGENCY_FATAL_INCREASE # High increase
            else:
                eye_closed_start = None

            # --- YAWNING/TALKING CHECK ---
            mouth_top = landmarks[MOUTH_TOP_INDEX]
            mouth_bottom = landmarks[MOUTH_BOTTOM_INDEX]
            mouth_dist = abs(mouth_top.y - mouth_bottom.y)
            mouth_open_norm = (mouth_dist / face_box_size) if face_box_size > 0.05 else mouth_dist
            mouth_history.append(mouth_open_norm)

            if mouth_dist > MOUTH_YAWN_THRESHOLD:
                if yawn_start_time is None:
                    yawn_start_time = current_time
                elif current_time - yawn_start_time > DISTRACTION_PERSISTENCE_TIME:
                    if current_frame_status == "🟢 Focused": 
                        current_frame_status = "😪 Yawning Detected"
                    emergency_rating_increase = max(emergency_rating_increase, EMERGENCY_INCREASE_ON_ALERT)
                    yawn_start_time = current_time 
            else:
                yawn_start_time = None
                
            if yawn_start_time is None and mouth_dist > MOUTH_TALKING_THRESHOLD:
                if mouth_open_start is None:
                    mouth_open_start = current_time
                elif current_time - mouth_open_start > DISTRACTION_PERSISTENCE_TIME:
                    if current_frame_status == "🟢 Focused":
                        current_frame_status = "💬 Talking Detected"
                    emergency_rating_increase = max(emergency_rating_increase, EMERGENCY_INCREASE_ON_ALERT)
            else:
                mouth_open_start = None

            # --- PHONE USAGE CHECK ---
            hand_near_face_and_gripping = False
            if hand_result.multi_hand_landmarks:
                for hand_landmarks in hand_result.multi_hand_landmarks:
                    thumb_tip = hand_landmarks.landmark[HAND_THUMB_TIP_INDEX]
                    index_tip = hand_landmarks.landmark[HAND_INDEX_TIP_INDEX]
                    hand_center = hand_landmarks.landmark[HAND_MIDDLE_FINGER_BASE]
                    dist_to_face_center_norm = math.dist([hand_center.x, hand_center.y], [face_center_x, face_center_y]) / face_box_size
                    is_proximate = (dist_to_face_center_norm < PROXIMITY_THRESHOLD_NORM) 
                    thumb_index_dist = math.dist([thumb_tip.x, thumb_tip.y], [index_tip.x, index_tip.y])
                    thumb_index_dist_norm = thumb_index_dist / face_box_size
                    is_gripping = (thumb_index_dist_norm < THUMB_INDEX_GRIP_THRESHOLD)
                    if is_proximate and is_gripping:
                        hand_near_face_and_gripping = True
                        break 
            
            phone_distraction_active = False
            if hand_near_face_and_gripping:
                if phone_usage_start is None:
                    phone_usage_start = current_time
                elif current_time - phone_usage_start > DISTRACTION_PERSISTENCE_TIME:
                    current_frame_status = "📱 Phone Usage Detected"
                    emergency_rating_increase = max(emergency_rating_increase, EMERGENCY_INCREASE_ON_ALERT)
                    phone_distraction_active = True
            else:
                phone_usage_start = None

            if phone_distraction_active:
                mouth_mean = float(np.mean(mouth_history)) if len(mouth_history) > 0 else 0.0
                mouth_var = float(np.var(mouth_history)) if len(mouth_history) > 0 else 0.0
                if mouth_mean > TALKING_MEAN_THRESHOLD_PHONE and mouth_var > TALKING_VARIANCE_THRESHOLD_PHONE:
                    current_frame_status = "📞 Talking on Phone Detected"

        # --- FACE LOST CHECK ---
        if not face_result.multi_face_landmarks:
            if face_lost_start is None:
                face_lost_start = current_time
            elif current_time - face_lost_start > DISTRACTION_PERSISTENCE_TIME:
                current_frame_status = "❌ Face Not Detected"
                emergency_rating_increase = EMERGENCY_FATAL_INCREASE # High increase
        else:
            face_lost_start = None
            
        # --- EMERGENCY RATING LOGIC (NEW) ---
        
        # 1. Decrease rating (decay)
        emergency_rating = max(0, emergency_rating - EMERGENCY_DECREASE_RATE) 
        
        # 2. Increase rating based on current threats
        emergency_rating = min(EMERGENCY_RATING_MAX, emergency_rating + emergency_rating_increase)
        
        # 3. Check for emergency trigger
        if emergency_rating >= EMERGENCY_THRESHOLD:
            # This triggers the 911/contact logic with cooldown
            trigger_emergency_alert() 
            
        # --- STANDARD ALERT LOGIC ---
        if current_frame_status != "🟢 Focused":
            audio_data = {
                "⚠️ Drowsy / Eyes Closed": ("beep.wav", "drowsy.mp3"),
                "😪 Yawning Detected": ("beep.wav", "freqyawning.mp3"),
                "💬 Talking Detected": ("beep.wav", "talking.mp3"),
                "📱 Phone Usage Detected": ("beep.wav", "mobile.mp3"),
                "📞 Talking on Phone Detected": ("beep.wav", "mobile.mp3"),  
                "❌ Face Not Detected": ("beep.wav", "noface.mp3"),
            }
            beep, voice = audio_data.get(current_frame_status, ("", ""))
            if play_alert_sequence(beep, voice, is_vibration_alert=vibration_needed):
                driver_score = max(MIN_SCORE, driver_score - STANDARD_PENALTY)
                alert_triggered = True

        if current_frame_status == "🟢 Focused":
            if current_time - last_reward_time >= REWARD_INTERVAL:
                driver_score = min(1000, driver_score + 1)
                last_reward_time = current_time
        
        driver_score = max(MIN_SCORE, driver_score)
        if alert_triggered:
            driver_status = current_frame_status
        elif (current_time - last_alert_time) >= alert_cooldown:
            driver_status = current_frame_status

        # --- DRAWING THE EMERGENCY BAR (NEW) ---
        bar_x, bar_y = w - 40, h - 200 # Position on the right side
        bar_width, bar_height = 20, 150
        
        # Calculate fill height based on percentage
        fill_pct = emergency_rating / EMERGENCY_RATING_MAX
        fill_height = int(bar_height * fill_pct)
        
        # Determine color: Neon Blue/Cyan up to 50%, Orange 50-90%, Red 90%+
        if emergency_rating < EMERGENCY_THRESHOLD * 0.5:
            bar_color = NEON_BLUE_COLOR 
        elif emergency_rating < EMERGENCY_THRESHOLD:
            bar_color = EMERGENCY_ORANGE_COLOR 
        else:
            bar_color = EMERGENCY_RED_COLOR 
            
        # Draw the background bar
        cv2.rectangle(frame, (bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height), (50, 50, 50), -1)
        # Draw the filled bar
        cv2.rectangle(frame, 
                      (bar_x, bar_y + bar_height - fill_height), 
                      (bar_x + bar_width, bar_y + bar_height), 
                      bar_color, 
                      -1)
        # Draw the outline
        cv2.rectangle(frame, (bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height), (200, 200, 200), 1)

        # Bar Label
        cv2.putText(frame, "EMERGENCY", (bar_x - 50, bar_y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, bar_color, 2)
        
        ret, buffer = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')

# --- FLASK ROUTES ---

@app.route('/')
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