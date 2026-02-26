// ==============================
// DriveGuard Futuristic Effects
// ==============================

// Neon glow pulse effect for title
const title = document.querySelector(".glow-title");
if (title) {
  setInterval(() => {
    title.style.textShadow = `0 0 ${Math.random() * 40 + 10}px cyan`;
  }, 500);
}

// Auto-reload camera feed if connection drops
const cameraFeed = document.getElementById("cameraFeed");
if (cameraFeed) {
  cameraFeed.onerror = () => {
    console.log("Camera feed lost. Reconnecting...");
    setTimeout(() => {
      cameraFeed.src = cameraFeed.src.split("?")[0] + "?" + new Date().getTime();
    }, 2000);
  };
}

// Floating particles background
const canvas = document.createElement("canvas");
const ctx = canvas.getContext("2d");
document.body.appendChild(canvas);
canvas.style.position = "fixed";
canvas.style.top = 0;
canvas.style.left = 0;
canvas.style.zIndex = -1;
canvas.width = window.innerWidth;
canvas.height = window.innerHeight;

const particles = Array.from({ length: 60 }, () => ({
  x: Math.random() * canvas.width,
  y: Math.random() * canvas.height,
  r: Math.random() * 2,
  dx: Math.random() * 1 - 0.5,
  dy: Math.random() * 1 - 0.5,
}));

function drawParticles() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "rgba(0,255,255,0.5)";
  particles.forEach((p) => {
    ctx.beginPath();
    ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
    ctx.fill();
    p.x += p.dx;
    p.y += p.dy;

    if (p.x < 0 || p.x > canvas.width) p.dx *= -1;
    if (p.y < 0 || p.y > canvas.height) p.dy *= -1;
  });
  requestAnimationFrame(drawParticles);
}
drawParticles();

// ==============================
// Driver Status & HUD Popup Logic
// ==============================

const aiStatus = document.getElementById("aiStatus");
const popup = document.getElementById("popupAlert");
const popupText = document.getElementById("popupText");
let popupTimeout;

// Connect to Flask SSE for live status updates
const evtSource = new EventSource("/status_stream");

evtSource.onmessage = (event) => {
  const data = event.data;

  // Update AI Status text
  aiStatus.textContent = data;

  // Determine alert type and popup text
  let showPopup = true;

  if (data.includes("Drowsy") || data.includes("Yawning")) {
    aiStatus.style.color = "#ff0000";
    popupText.textContent = "⚠️ Drowsiness Detected!";
  } else if (data.includes("Phone")) {
    aiStatus.style.color = "#ff0040";
    popupText.textContent = "📱 Phone Usage Detected!";
  } else if (data.includes("Drinking")) {
    aiStatus.style.color = "#ff0040";
    popupText.textContent = "🥤 Drinking/Eating Detected!";
  } else if (data.includes("Talking")) {
    aiStatus.style.color = "#ff0040";
    popupText.textContent = "💬 Talking Detected!";
  } else if (data.includes("Face Not Detected")) {
    aiStatus.style.color = "#ffbb00";
    popupText.textContent = "❌ Face Not Detected!";
  } else {
    showPopup = false;
    aiStatus.style.color = "#00ffcc";
  }

  // Show or hide popup
  if (showPopup) {
    popup.style.display = "block";
    popup.style.animation = "pulseAlert 1.5s infinite alternate";

    clearTimeout(popupTimeout);
    popupTimeout = setTimeout(() => {
      popup.style.display = "none";
    }, 3000);
  } else {
    popup.style.display = "none";
  }
};

// Adjust canvas on window resize
window.addEventListener("resize", () => {
  canvas.width = window.innerWidth;
  canvas.height = window.innerHeight;
});
