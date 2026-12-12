# J.A.R.V.I.S — Windows AI Desktop Assistant

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Gemini AI](https://img.shields.io/badge/Google_Gemini-Vision_%26_Chat-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white)
![UI](https://img.shields.io/badge/UI-CustomTkinter_Dark-1f2937?style=for-the-badge)

A voice- and text-controlled Windows personal assistant powered by **Google Gemini** (`google-genai`), featuring live screen vision automation, Hinglish conversational memory, instant local OS shortcuts, and real-time system telemetry.

---

## ✨ Key Features

- **🎙️ Continuous Voice & Wake-Word Engine:** Uses `sounddevice` with automatic ambient noise calibration (zero PyAudio C++ build issues) and supports Hindi/English (`hi-IN`, `en-IN`, `en-US`) recognition.
- **👁️ Gemini Vision Screen Agent:** Captures logical-DPI-scaled screenshots and executes multi-step GUI actions (`click`, `type`, `key`, `hotkey`) with Unicode/Hindi clipboard support and mandatory user confirmation prompts.
- **⚡ Instant Zero-Latency Commands:** Opens desktop apps (`Chrome`, `VS Code`, `Word`, `Excel`, `CMD`, `Task Manager`), adjusts system volume, sets background timers, captures screenshots, and locks Windows locally without waiting for API calls.
- **💬 Hinglish Memory & Idle Companion:** Maintains rolling conversational context and optionally initiates friendly check-ins when idle.
- **📊 Live System Telemetry:** Real-time CPU, RAM, Disk, Battery, and top memory-consuming processes monitor built directly into the dashboard.
- **🔐 Bring-Your-Own-Key (BYOK) Security:** Ships with zero hardcoded secrets. Users enter their own free Gemini API key directly inside the GUI **Settings** tab (stored locally in `jarvis_config.json`, ignored by Git).

---

## 🛠️ Tech Stack

| Layer | Technology |
| :--- | :--- |
| **AI & Vision Brain** | `google-genai` (Gemini API with JSON structured actions) |
| **GUI Framework** | `customtkinter` (Modern dark-mode multi-tab desktop UI) |
| **Audio & Speech** | `sounddevice`, `numpy`, `SpeechRecognition`, `pyttsx3` |
| **Desktop Automation** | `pyautogui`, `pyperclip`, `Pillow`, `subprocess` |
| **System Monitoring** | `psutil` |

---

## 🚀 Installation & Setup

### 1. Clone the repository
```bash
git clone [https://github.com/GauravGitsAi/jarvis-pc-assistant.git](https://github.com/GauravGitsAi/jarvis-pc-assistant.git)
cd jarvis-pc-assistant

pip install -r requirements.txt

python main.py