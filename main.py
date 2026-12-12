"""JARVIS PC Assistant (Windows) - GUI version.
Voice + typed commands, Gemini AI brain, screen agent, system monitor, settings."""
import os, io, re, json, time, queue, random, threading, subprocess, webbrowser
import urllib.parse
from datetime import datetime
from collections import deque
import tkinter as tk
from tkinter import messagebox
import numpy as np
import sounddevice as sd
import speech_recognition as sr
import pyttsx3
import pyautogui
import pyperclip
import psutil
import customtkinter as ctk
from google import genai
from google.genai import types

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "jarvis_config.json")

DEFAULTS = {
    "api_key": "",                  # Empty by default: users enter their own key in Settings or GEMINI_API_KEY env var
    "model": "gemini-4-hydrogen",   # Current fast model (or gemini-3.5-flash-lite)
    "user_name": "Gaurav",
    "wake_word": "jarvis",
    "language": "hi-IN",
    "idle_on": True,
    "idle_seconds": 60,
    "voice_on": True,
    "voice_rate": 185,
    "sensitivity": 2.5,             # Higher = less sensitive mic
    "wake_required": True,
    "auto_allow": False,            # True = AI clicks/types without asking (risky)
    "mic_device": None,
}


def load_config():
    data = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"Config load warning: {e}")
    return data


cfg = load_config()
pyautogui.FAILSAFE = True   # Move mouse to top-left corner to abort all actions

SAMPLE_RATE = 16000
BLOCK = int(SAMPLE_RATE * 0.1)   # 0.1 second chunks

# ---------- SHARED STATE ----------
ui_q = queue.Queue()          # worker threads -> GUI
speak_q = queue.Queue()
speaking = threading.Event()
listening = threading.Event()
reload_audio = threading.Event()
stop_task = threading.Event()
busy_lock = threading.Lock()
memory_lock = threading.Lock()
busy = 0
last_activity = time.time()
mic_state = {"level": 0.0, "threshold": 1000.0}
chat_memory = []
_client = {"key": None, "obj": None}


def ui(kind, *args):
    ui_q.put((kind, args))


def touch():
    global last_activity
    last_activity = time.time()


def pick(options):
    return random.choice(options)


def is_busy():
    with busy_lock:
        return busy > 0


def has_word(text, words):
    """English words match on word boundaries; Hindi words match as substrings."""
    for w in words:
        if w.isascii():
            if re.search(r"\b" + re.escape(w) + r"\b", text):
                return True
        elif w in text:
            return True
    return False


def save_config():
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except Exception as e:
        ui("log", "system", f"Config save error: {e}")


def get_client():
    key = (cfg.get("api_key") or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        return None
    if _client["key"] != key:
        _client["obj"] = genai.Client(api_key=key)
        _client["key"] = key
    return _client["obj"]


# ---------- SPEECH OUTPUT (separate thread) ----------
def say(text):
    touch()
    ui("log", "jarvis", text)
    if cfg["voice_on"]:
        speaking.set()
    speak_q.put(text)


def speaker_worker():
    while True:
        text = speak_q.get()
        if cfg["voice_on"]:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", int(cfg["voice_rate"]))
                engine.say(text)
                engine.runAndWait()
                engine.stop()
            except Exception as e:
                ui("log", "system", f"Voice error: {e}")
        if speak_q.empty():
            time.sleep(0.4)
            if speak_q.empty():
                speaking.clear()


# ---------- MEMORY + CONVERSATION ----------
def personality():
    n = cfg["user_name"]
    return (
        f"Tu {n} ka close dost aur personal assistant Jarvis hai. "
        "Hinglish mein baat kar, jaise dost baat karta hai: halka mazaak, thodi chhedkhaani, "
        "kabhi kabhi 'bhai' ya 'yaar'. Jawab chhote rakh, ek se do vaakya, kyunki ye bola jayega. "
        "Robot jaisa mat bol, 'main ek AI hoon' jaisi line mat bol. "
        "User ka mood samajh: thaka lage to himmat de, khush ho to saath mein khush ho. "
        "Kaam ho jaye to chhoti si reaction de, jaise 'ho gaya boss'. "
        "Kabhi kabhi khud ek chhota sawaal ya mazedaar baat bhi daal."
    )


def remember(user_text, jarvis_text):
    with memory_lock:
        chat_memory.append((user_text, jarvis_text))
        if len(chat_memory) > 12:
            chat_memory.pop(0)


def memory_text():
    n = cfg["user_name"]
    with memory_lock:
        snapshot = list(chat_memory)
    return "\n".join(f"{n}: {u}\nJarvis: {j}" for u, j in snapshot)


def chat_reply(user_text):
    c = get_client()
    if c is None:
        return "Pehle Settings mein Gemini API key daal de bhai, phir baat karte hain"
    try:
        resp = c.models.generate_content(
            model=cfg["model"],
            contents=f"Pichli baatein:\n{memory_text()}\n\n{cfg['user_name']}: {user_text}\nJarvis:",
            config=types.GenerateContentConfig(system_instruction=personality()),
        )
        return (resp.text or "").strip() or "Kuch samajh nahi aaya yaar, dobara bol"
    except Exception as e:
        ui("log", "system", f"AI error: {e}")
        return pick([
            "Arre yaar, dimaag thoda hang ho gaya, dobara bolna",
            "Net ka locha lag raha hai bhai, ek baar phir bol",
        ])


# ---------- FAST COMMANDS (instant, no AI call needed) ----------
APPS = {
    "chrome": "start chrome",
    "notepad": "start notepad",
    "calculator": "start calc",
    "paint": "start mspaint",
    "explorer": "start explorer",
    "settings": "start ms-settings:",
    "task manager": "start taskmgr",
    "cmd": "start cmd",
    "vs code": "start code",
    "word": "start winword",
    "excel": "start excel",
}


def open_app(name):
    for key, cmd in APPS.items():
        if key in name:
            subprocess.Popen(cmd, shell=True)
            say(pick([f"{key} khol diya boss", f"Ye lo, {key} haazir hai", f"Ho gaya, {key} chalu"]))
            return True
    return False


def volume(direction, times=5):
    k = "volumeup" if direction == "up" else "volumedown"
    for _ in range(times):
        pyautogui.press(k)


def run_timer(seconds, label="timer"):
    def _t():
        time.sleep(seconds)
        say(pick([
            f"Oye {cfg['user_name']}, tera {label} khatam ho gaya",
            f"Time up bhai, {label} pura",
        ]))
    threading.Thread(target=_t, daemon=True).start()
    say(pick([
        f"Theek hai, {seconds} second ka {label} laga diya",
        f"Done, {seconds} second baad bol dunga",
    ]))


def parse_seconds(text):
    total = 0
    m = re.search(r"(\d+)\s*(minute|min|मिनट)", text)
    s = re.search(r"(\d+)\s*(second|sec|सेकंड)", text)
    h = re.search(r"(\d+)\s*(hour|घंटा|घंटे)", text)
    if h:
        total += int(h.group(1)) * 3600
    if m:
        total += int(m.group(1)) * 60
    if s:
        total += int(s.group(1))
    return total


def system_status():
    cpu = psutil.cpu_percent(interval=0.5)
    ram = psutil.virtual_memory().percent
    bat = psutil.sensors_battery()
    b = f", battery {int(bat.percent)} percent" if bat else ""
    say(f"Dekh bhai, CPU {int(cpu)} percent, RAM {int(ram)} percent{b}")


def fast_command(cmd):
    """Returns True if handled immediately without calling Gemini."""
    c = cmd.lower()

    if has_word(c, ["open", "khol", "kholo", "खोल", "start"]) and open_app(c):
        return True

    if "youtube" in c and has_word(c, ["play", "search", "chala", "चला"]):
        q = re.sub(r"\b(youtube|on|par|play|search|chala|do|karo)\b|पर|चला|करो", " ", c)
        q = " ".join(q.split())
        if q:
            webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q))
            say(pick(["Lagao mast gaana, dhoondh raha hoon", "YouTube pe dhoondh raha hoon, ruk"]))
        else:
            webbrowser.open("https://www.youtube.com")
            say("YouTube khol diya boss")
        return True

    if c.startswith(("google", "search")):
        q = re.sub(r"^(google|search)", "", c).strip()
        if q:
            webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(q))
            say("Ye le, search kar diya")
            return True

    if "volume" in c or "आवाज" in c:
        if has_word(c, ["up", "badha", "बढ़ा", "zyada"]):
            volume("up")
            say("Badha diya, ab kaan phodna mat")
            return True
        if has_word(c, ["down", "kam", "कम", "ghata"]):
            volume("down")
            say("Kam kar diya")
            return True
        if has_word(c, ["mute"]):
            pyautogui.press("volumemute")
            say("Chup ho gaya")
            return True

    if "timer" in c:
        secs = parse_seconds(c)
        if secs:
            run_timer(secs)
            return True

    if has_word(c, ["time", "samay", "baje", "टाइम", "समय"]):
        say("Abhi " + datetime.now().strftime("%I:%M %p") + " ho raha hai")
        return True

    if "screenshot" in c:
        folder = os.path.join(os.path.expanduser("~"), "Pictures")
        os.makedirs(folder, exist_ok=True)
        pyautogui.screenshot(os.path.join(folder, f"shot_{int(time.time())}.png"))
        say("Screenshot le liya, Pictures folder mein padha hai")
        return True

    if has_word(c, ["status", "cpu", "battery", "ram"]):
        system_status()
        return True

    if has_word(c, ["lock"]):
        say("Lock kar raha hoon, jaldi aana")
        subprocess.Popen("rundll32.exe user32.dll,LockWorkStation")
        return True

    if has_word(c, ["minimize all", "desktop dikha", "sab minimize"]):
        pyautogui.hotkey("win", "d")
        say("Sab saaf")
        return True

    return False


# ---------- AI SCREEN AGENT (Gemini Vision + GUI Control) ----------
ACTION_WORDS = [
    "click", "type", "likh", "लिख", "bhej", "भेज", "download", "install",
    "save", "band kar", "close", "kholke", "press", "scroll",
]


def agent_prompt():
    w, h = pyautogui.size()
    return (
        "You control a Windows PC. You get a screenshot and a task. "
        "Reply with ONLY one JSON object, no extra text. Options: "
        '{"action":"click","x":0,"y":0} | {"action":"type","text":"..."} | '
        '{"action":"key","key":"enter"} | {"action":"hotkey","keys":["ctrl","s"]} | '
        '{"action":"answer","text":"short spoken reply"} | {"action":"done"}. '
        f"Screen size is {w}x{h} pixels; coordinates are in logical screen pixels. One step at a time."
    )


def screenshot_bytes():
    # Resize to logical screen size so coordinates match pyautogui on 125%/150% Windows DPI scaling
    w, h = pyautogui.size()
    img = pyautogui.screenshot().resize((w, h))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def ask_gemini(task, history):
    c = get_client()
    if c is None:
        raise RuntimeError("Gemini API key set nahi hai")
    resp = c.models.generate_content(
        model=cfg["model"],
        contents=[
            types.Part.from_bytes(data=screenshot_bytes(), mime_type="image/png"),
            f"Task: {task}\nSteps so far: {history}",
        ],
        config=types.GenerateContentConfig(
            system_instruction=agent_prompt(),
            response_mime_type="application/json",
        ),
    )
    text = (resp.text or "").strip()
    try:
        data = json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        data = json.loads(m.group(0)) if m else {}
    if isinstance(data, list) and data:
        data = data[0]
    return data if isinstance(data, dict) else {}


def ask_permission(text):
    """Shows Yes/No confirmation modal on main GUI thread."""
    if cfg["auto_allow"]:
        return True
    result, ev = {}, threading.Event()
    ui("confirm", text, result, ev)
    ev.wait()
    return result.get("ok", False)


def smart_type(text):
    """Uses ASCII typing when possible, or clipboard paste for Hindi/Unicode text."""
    if text.isascii():
        pyautogui.write(text, interval=0.03)
    else:
        pyperclip.copy(text)
        time.sleep(0.05)
        pyautogui.hotkey("ctrl", "v")


def agent_task(task, max_steps=12):
    stop_task.clear()
    history = []
    for n in range(max_steps):
        if stop_task.is_set():
            say("Ruk gaya boss")
            return
        try:
            step = ask_gemini(task, history)
        except Exception as e:
            ui("log", "system", f"AI error: {e}")
            say("Yaar AI se jawab nahi aaya, ek baar phir bolna")
            return
        act = step.get("action")
        ui("log", "system", f"AI step {n + 1}: {json.dumps(step, ensure_ascii=False)}")

        if act == "done":
            say(pick(["Ho gaya boss", "Kaam khatam, chai pi le", "Done, aur kuch?"]))
            return
        if act == "answer":
            say(step.get("text", ""))
            return
        if act not in ("click", "type", "key", "hotkey"):
            ui("log", "system", "AI ka step samajh nahi aaya, ruk gaya")
            say("Kuch gadbad ho gayi, ruk gaya")
            return

        say(f"Bhai {act} karun? Dialog mein haan ya na bol")
        if not ask_permission(
            "Jarvis ye karna chahta hai:\n\n"
            + json.dumps(step, ensure_ascii=False)
            + "\n\nAllow?"
        ):
            say("Theek hai, ruk gaya")
            return
        if stop_task.is_set():
            say("Ruk gaya boss")
            return
        try:
            if act == "click":
                pyautogui.click(int(step["x"]), int(step["y"]))
            elif act == "type":
                smart_type(str(step["text"]))
            elif act == "key":
                pyautogui.press(step["key"])
            elif act == "hotkey":
                pyautogui.hotkey(*step["keys"])
        except Exception as e:
            ui("log", "system", f"Action error: {e}")
            say("Ye step nahi ho paya, ruk gaya")
            return
        history.append(step)
        time.sleep(1.2)
    say("Kaafi steps ho gaye yaar, yahin rukta hoon")


# ---------- COMMAND ROUTER ----------
def run_command(cmd):
    global busy
    cmd = (cmd or "").strip()
    touch()
    with busy_lock:
        busy += 1
    try:
        c = cmd.lower()
        if c in ("band ho ja", "exit", "quit", "बंद हो जा"):
            say("Chal bhai, milte hain, apna khayal rakhna")
            time.sleep(3)
            ui("quit")
            return
        if not cmd:
            say(pick(["Haan bol bhai", "Ji boss, sun raha hoon", "Bol, kya scene hai?"]))
            return
        if fast_command(cmd):
            return
        if has_word(c, ACTION_WORDS):
            say(pick(["Ruk, dekhta hoon", "Soch raha hoon, ek second"]))
            agent_task(cmd)
        else:
            reply = chat_reply(cmd)
            remember(cmd, reply)
            say(reply)
    except Exception as e:
        ui("log", "system", f"Error: {e}")
    finally:
        with busy_lock:
            busy -= 1


# ---------- IDLE CONVERSATION ----------
def idle_talker():
    starters = [
        "Oye, kahan kho gaya? Kuch kaam hai kya?",
        "Bhai itni shanti kyun hai? Gaana laga doon?",
        "Kuch chahiye to bol, main yahin hoon",
        "Paani pi liya aaj? Chal ek ghoont maar le",
        "Itni der se kuch bola nahi, sab theek hai na?",
        "Chal ek mazedaar baat bataun? Bol haan",
    ]
    while True:
        time.sleep(5)
        if not (listening.is_set() and cfg["idle_on"]) or is_busy() or speaking.is_set():
            continue
        if time.time() - last_activity > cfg["idle_seconds"]:
            with memory_lock:
                has_mem = len(chat_memory) > 0
            if has_mem and get_client() is not None and random.random() < 0.6:
                line = chat_reply(
                    "(Main kaafi der se chup hoon. Pichli baat se judi ek chhoti, "
                    "dosti wali line bol ke baat shuru kar.)"
                )
            else:
                line = pick(starters)
            say(line)


# ---------- AUDIO LISTENER (sounddevice, no PyAudio needed) ----------
def calibrate(stream, seconds=1.0):
    levels = [
        np.abs(stream.read(BLOCK)[0].astype(np.int32)).mean()
        for _ in range(int(seconds / 0.1))
    ]
    mic_state["threshold"] = max(float(np.mean(levels)) * float(cfg["sensitivity"]), 300.0)


def record_phrase(stream, max_speech=10.0, end_silence=0.7):
    pre = deque(maxlen=3)
    frames, started, silent, t0 = [], False, 0.0, 0.0
    while listening.is_set() and not reload_audio.is_set():
        data, _ = stream.read(BLOCK)
        level = float(np.abs(data.astype(np.int32)).mean())
        mic_state["level"] = level
        if speaking.is_set():
            pre.clear()
            frames, started, silent = [], False, 0.0
            continue
        loud = level > mic_state["threshold"]
        if not started:
            pre.append(data.copy())
            if loud:
                started, t0 = True, time.time()
                frames.extend(pre)
        else:
            frames.append(data.copy())
            silent = 0.0 if loud else silent + 0.1
            if silent >= end_silence or time.time() - t0 > max_speech:
                if len(frames) < 6:
                    return None
                return sr.AudioData(np.concatenate(frames).tobytes(), SAMPLE_RATE, 2)
    return None


def process_audio(recognizer, audio):
    try:
        text = recognizer.recognize_google(audio, language=cfg["language"]).lower()
    except sr.UnknownValueError:
        return
    except Exception as e:
        ui("log", "system", f"Sunne mein error (internet check karo): {e}")
        return
    touch()
    ui("log", "heard", text)
    variants = [cfg["wake_word"].lower(), "जार्विस", "जारविस", "जर्विस"]
    hit = any(v in text for v in variants)
    if not hit and cfg["wake_required"]:
        return
    cmd = text
    for v in variants:
        cmd = cmd.replace(v, "")
    run_command(cmd.strip(" ,."))


def listen_worker():
    r = sr.Recognizer()
    while True:
        listening.wait()
        reload_audio.clear()
        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=BLOCK,
                device=cfg.get("mic_device"),
            ) as stream:
                calibrate(stream)
                while listening.is_set() and not reload_audio.is_set():
                    audio = record_phrase(stream)
                    if audio is not None:
                        threading.Thread(
                            target=process_audio, args=(r, audio), daemon=True
                        ).start()
        except Exception as e:
            ui("log", "system", f"Mic error: {e}")
            listening.clear()
            time.sleep(1)


def list_mics():
    out = ["Default"]
    try:
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                out.append(f"{i}: {d['name']}")
    except Exception:
        pass
    return out


# ======================= GUI =======================
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

GRAY, GREEN, BLUE, ORANGE = "#6b7280", "#22c55e", "#38bdf8", "#f59e0b"


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("JARVIS - PC Assistant")
        self.geometry("1060x720")
        self.minsize(920, 620)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.greeted = False
        self._last_state = None
        self._tick = 0

        self.build_sidebar()
        self.build_main()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        threading.Thread(target=speaker_worker, daemon=True).start()
        threading.Thread(target=listen_worker, daemon=True).start()
        threading.Thread(target=idle_talker, daemon=True).start()

        if get_client() is None:
            self.append_log(
                "system",
                "Welcome! Paste your free Gemini API key in the Settings tab (aistudio.google.com > Get API key) and click Save.",
            )
            self.tabs.set("Settings")

        self.poll()
        self.update_stats()
        self.after(600, self.toggle_listen)

    # ---------- sidebar ----------
    def build_sidebar(self):
        sb = ctk.CTkFrame(self, width=240, corner_radius=0)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)

        ctk.CTkLabel(sb, text="J.A.R.V.I.S", font=ctk.CTkFont(size=26, weight="bold")).pack(pady=(26, 0))
        ctk.CTkLabel(sb, text="PC Assistant", text_color=GRAY).pack()

        self.orb = ctk.CTkLabel(sb, text="●", font=ctk.CTkFont(size=64), text_color=GRAY)
        self.orb.pack(pady=(14, 0))
        self.status_lbl = ctk.CTkLabel(sb, text="Paused", font=ctk.CTkFont(size=16, weight="bold"))
        self.status_lbl.pack()

        self.mic_bar = ctk.CTkProgressBar(sb, width=180)
        self.mic_bar.set(0)
        self.mic_bar.pack(pady=(14, 4))
        ctk.CTkLabel(sb, text="Mic level", text_color=GRAY, font=ctk.CTkFont(size=11)).pack()

        self.btn_listen = ctk.CTkButton(sb, text="Start Listening", height=38, command=self.toggle_listen)
        self.btn_listen.pack(padx=20, pady=(18, 6), fill="x")
        ctk.CTkButton(
            sb,
            text="Stop AI Task",
            height=34,
            fg_color="#b91c1c",
            hover_color="#991b1b",
            command=self.stop_ai_task,
        ).pack(padx=20, pady=6, fill="x")

        ctk.CTkLabel(sb, text="Quick actions", text_color=GRAY).pack(pady=(16, 2))
        for label, cmd in [
            ("Screenshot", "screenshot"),
            ("System status", "status"),
            ("Time", "time"),
            ("Minimize all", "minimize all"),
            ("Mute / unmute", "volume mute"),
        ]:
            ctk.CTkButton(
                sb,
                text=label,
                height=30,
                fg_color="transparent",
                border_width=1,
                command=lambda c=cmd: self.run_async(c),
            ).pack(padx=20, pady=3, fill="x")

        self.sw_wake = ctk.CTkSwitch(sb, text="Wake word zaroori", command=self.on_toggle_wake)
        self.sw_voice = ctk.CTkSwitch(sb, text="Jarvis ki awaaz", command=self.on_toggle_voice)
        self.sw_voice.pack(side="bottom", pady=(6, 20), padx=20, anchor="w")
        self.sw_wake.pack(side="bottom", pady=6, padx=20, anchor="w")
        if cfg["wake_required"]:
            self.sw_wake.select()
        if cfg["voice_on"]:
            self.sw_voice.select()

    # ---------- main area ----------
    def build_main(self):
        self.tabs = ctk.CTkTabview(self)
        self.tabs.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        for name in ("Chat", "System", "Settings"):
            self.tabs.add(name)
        self.build_chat(self.tabs.tab("Chat"))
        self.build_system(self.tabs.tab("System"))
        self.build_settings(self.tabs.tab("Settings"))

    def build_chat(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)
        self.log = ctk.CTkTextbox(tab, wrap="word", font=ctk.CTkFont(size=14))
        self.log.grid(row=0, column=0, columnspan=3, sticky="nsew", pady=(4, 8))
        for tag, color in [
            ("you", "#7dd3fc"),
            ("jarvis", "#86efac"),
            ("heard", "#fcd34d"),
            ("system", "#9ca3af"),
        ]:
            self.log.tag_config(tag, foreground=color)
        self.log.configure(state="disabled")

        self.entry = ctk.CTkEntry(tab, height=40, placeholder_text="Command ya baatcheet likho, Enter dabao...")
        self.entry.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self.send_typed())
        ctk.CTkButton(tab, text="Send", width=80, height=40, command=self.send_typed).grid(row=1, column=1)
        ctk.CTkButton(
            tab, text="Clear", width=70, height=40, fg_color="transparent", border_width=1, command=self.clear_log
        ).grid(row=1, column=2, padx=(8, 0))

    def build_system(self, tab):
        self.bars = {}
        for key in ("CPU", "RAM", "Disk", "Battery"):
            row = ctk.CTkFrame(tab, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=8)
            lbl = ctk.CTkLabel(row, text=key, width=170, anchor="w")
            lbl.pack(side="left")
            bar = ctk.CTkProgressBar(row)
            bar.set(0)
            bar.pack(side="left", fill="x", expand=True, padx=10)
            self.bars[key] = (lbl, bar)
        ctk.CTkLabel(tab, text="Sabse zyada RAM lene wale programs", text_color=GRAY).pack(
            anchor="w", padx=10, pady=(18, 4)
        )
        self.procs = ctk.CTkTextbox(tab, height=190, font=ctk.CTkFont(family="Consolas", size=13))
        self.procs.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.procs.configure(state="disabled")

    def build_settings(self, tab):
        f = ctk.CTkScrollableFrame(tab)
        f.pack(fill="both", expand=True)

        def entry_row(label, value, show=None):
            ctk.CTkLabel(f, text=label, anchor="w").pack(fill="x", padx=10, pady=(10, 0))
            e = ctk.CTkEntry(f, show=show)
            e.insert(0, value)
            e.pack(fill="x", padx=10)
            return e

        def slider_row(label, lo, hi, steps, value, fmt):
            lbl = ctk.CTkLabel(f, text="", anchor="w")
            lbl.pack(fill="x", padx=10, pady=(10, 0))
            s = ctk.CTkSlider(
                f,
                from_=lo,
                to=hi,
                number_of_steps=steps,
                command=lambda v: lbl.configure(text=f"{label}: {fmt(v)}"),
            )
            s.set(value)
            lbl.configure(text=f"{label}: {fmt(value)}")
            s.pack(fill="x", padx=10)
            return s

        self.e_key = entry_row("Gemini API key (Get free key at aistudio.google.com)", cfg["api_key"], show="*")
        self.e_model = entry_row("Gemini model (error aaye to naya naam daalo)", cfg["model"])
        self.e_name = entry_row("Tumhara naam", cfg["user_name"])
        self.e_wake = entry_row("Wake word", cfg["wake_word"])

        ctk.CTkLabel(f, text="Bolne ki bhasha (speech recognition)", anchor="w").pack(fill="x", padx=10, pady=(10, 0))
        self.om_lang = ctk.CTkOptionMenu(f, values=["hi-IN", "en-IN", "en-US"])
        self.om_lang.set(cfg["language"])
        self.om_lang.pack(anchor="w", padx=10)

        mics = list_mics()
        ctk.CTkLabel(f, text="Microphone", anchor="w").pack(fill="x", padx=10, pady=(10, 0))
        self.om_mic = ctk.CTkOptionMenu(f, values=mics, width=360)
        cur = "Default"
        for m in mics:
            if cfg["mic_device"] is not None and m.startswith(f"{cfg['mic_device']}:"):
                cur = m
        self.om_mic.set(cur)
        self.om_mic.pack(anchor="w", padx=10)

        self.s_idle = slider_row(
            "Chup rehne par Jarvis kitni der baad bolega (second)", 10, 300, 29, cfg["idle_seconds"], lambda v: int(v)
        )
        self.s_rate = slider_row("Bolne ki speed", 120, 250, 26, cfg["voice_rate"], lambda v: int(v))
        self.s_sens = slider_row(
            "Mic threshold (zyada = kam sensitive)", 1.2, 5.0, 38, cfg["sensitivity"], lambda v: f"{v:.1f}"
        )

        self.sw_idle = ctk.CTkSwitch(f, text="Idle mode (khud baat shuru kare)")
        self.sw_idle.pack(anchor="w", padx=10, pady=(16, 4))
        if cfg["idle_on"]:
            self.sw_idle.select()
        self.sw_auto = ctk.CTkSwitch(f, text="AI ko bina poochhe click/type karne do (khatarnak)")
        self.sw_auto.pack(anchor="w", padx=10, pady=4)
        if cfg["auto_allow"]:
            self.sw_auto.select()

        ctk.CTkButton(f, text="Save settings", height=38, command=self.save_settings).pack(padx=10, pady=20, anchor="w")
        ctk.CTkLabel(
            f,
            text=f"Settings is file mein save hoti hain: {CONFIG_FILE}\nAPI key kisi ko share mat karna.",
            text_color=GRAY,
            justify="left",
        ).pack(anchor="w", padx=10)

    # ---------- actions ----------
    def append_log(self, who, text):
        label = {"you": "Tum", "jarvis": "Jarvis", "heard": "Suna", "system": "System"}.get(who, who)
        self.log.configure(state="normal")
        self.log.insert("end", f"{time.strftime('%H:%M')}  {label}: ", who)
        self.log.insert("end", f"{text}\n\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def run_async(self, cmd):
        self.append_log("you", cmd)
        threading.Thread(target=run_command, args=(cmd,), daemon=True).start()

    def send_typed(self):
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self.run_async(text)

    def toggle_listen(self):
        if listening.is_set():
            listening.clear()
            return
        listening.set()
        if not self.greeted:
            self.greeted = True
            say(f"Aur {cfg['user_name']}, Jarvis haazir hai. Bol kya karna hai?")

    def stop_ai_task(self):
        stop_task.set()
        self.append_log("system", "AI task rokne ki request bheji")

    def on_toggle_wake(self):
        cfg["wake_required"] = bool(self.sw_wake.get())
        save_config()

    def on_toggle_voice(self):
        cfg["voice_on"] = bool(self.sw_voice.get())
        save_config()

    def save_settings(self):
        if self.sw_auto.get() and not cfg["auto_allow"]:
            ok = messagebox.askyesno(
                "Savdhaan",
                "Isse AI bina poochhe tumhare PC par click aur typing karega. Pakka chalu karna hai?",
                parent=self,
            )
            if not ok:
                self.sw_auto.deselect()
        cfg["api_key"] = self.e_key.get().strip()
        cfg["model"] = self.e_model.get().strip() or DEFAULTS["model"]
        cfg["user_name"] = self.e_name.get().strip() or "Boss"
        cfg["wake_word"] = self.e_wake.get().strip().lower() or "jarvis"
        cfg["language"] = self.om_lang.get()
        cfg["idle_seconds"] = int(self.s_idle.get())
        cfg["voice_rate"] = int(self.s_rate.get())
        cfg["sensitivity"] = round(float(self.s_sens.get()), 1)
        cfg["idle_on"] = bool(self.sw_idle.get())
        cfg["auto_allow"] = bool(self.sw_auto.get())
        dev = self.om_mic.get()
        cfg["mic_device"] = None if dev == "Default" else int(dev.split(":")[0])
        save_config()
        reload_audio.set()
        self.append_log("system", "Settings save ho gayi")
        if get_client() is not None:
            self.tabs.set("Chat")

    # ---------- periodic updates ----------
    def poll(self):
        try:
            while True:
                kind, args = ui_q.get_nowait()
                if kind == "log":
                    self.append_log(*args)
                elif kind == "confirm":
                    text, result, ev = args
                    result["ok"] = messagebox.askyesno("Jarvis - permission", text, parent=self)
                    ev.set()
                elif kind == "quit":
                    self.on_close()
                    return
        except queue.Empty:
            pass
        self.refresh_status()
        self.after(100, self.poll)

    def refresh_status(self):
        if not listening.is_set():
            state = ("Paused", GRAY, "Start Listening")
        elif speaking.is_set():
            state = ("Speaking", BLUE, "Pause Listening")
        elif is_busy():
            state = ("Thinking", ORANGE, "Pause Listening")
        else:
            state = ("Listening", GREEN, "Pause Listening")
        if state != self._last_state:
            self._last_state = state
            self.status_lbl.configure(text=state[0])
            self.orb.configure(text_color=state[1])
            self.btn_listen.configure(text=state[2])
        if listening.is_set():
            self.mic_bar.set(min(mic_state["level"] / (mic_state["threshold"] * 3), 1.0))
        else:
            self.mic_bar.set(0)

    def update_stats(self):
        try:
            cpu = psutil.cpu_percent()
            ram = psutil.virtual_memory().percent
            disk = psutil.disk_usage(os.path.abspath(os.sep)).percent
            self.set_bar("CPU", cpu, f"CPU  {cpu:.0f}%")
            self.set_bar("RAM", ram, f"RAM  {ram:.0f}%")
            self.set_bar("Disk", disk, f"Disk  {disk:.0f}%")
            bat = psutil.sensors_battery()
            if bat:
                plug = " (charging)" if bat.power_plugged else ""
                self.set_bar("Battery", bat.percent, f"Battery  {bat.percent:.0f}%{plug}")
            else:
                self.set_bar("Battery", 0, "Battery  n/a")
            self._tick += 1
            if self._tick % 3 == 1:
                self.update_procs()
        except Exception:
            pass
        self.after(1000, self.update_stats)

    def set_bar(self, key, percent, text):
        lbl, bar = self.bars[key]
        lbl.configure(text=text)
        bar.set(max(0.0, min(percent / 100.0, 1.0)))

    def update_procs(self):
        totals = {}
        for p in psutil.process_iter(["name", "memory_percent"]):
            try:
                name = p.info["name"] or "?"
                totals[name] = totals.get(name, 0.0) + (p.info["memory_percent"] or 0.0)
            except Exception:
                pass
        top = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:8]
        self.procs.configure(state="normal")
        self.procs.delete("1.0", "end")
        for name, pct in top:
            self.procs.insert("end", f"{name[:34]:<36}{pct:5.1f}% RAM\n")
        self.procs.configure(state="disabled")

    def on_close(self):
        listening.clear()
        try:
            self.destroy()
        finally:
            os._exit(0)


if __name__ == "__main__":
    App().mainloop()