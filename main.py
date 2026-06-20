import streamlit as st
import os, whisper, json, re
from moviepy.editor import VideoFileClip, ImageClip, CompositeVideoClip
import numpy as np
from google import genai
from PIL import Image, ImageDraw, ImageFont

# Google Auth Imports
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# ================= CONFIG & SETUP =================
st.set_page_config(page_title="AI Creator OS", page_icon="🎬", layout="wide")
os.environ["PYTHONIOENCODING"] = "utf-8"

# Retrieve API Key
try:
    GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
except:
    st.error("Please set GEMINI_API_KEY in .streamlit/secrets.toml")
    st.stop()

client = genai.Client(api_key=GEMINI_API_KEY)
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# ================= SESSION STATE =================
if "generated_clips" not in st.session_state:
    st.session_state.generated_clips = []
if "processing_complete" not in st.session_state:
    st.session_state.processing_complete = False

# ================= HELPER FUNCTIONS =================
@st.cache_resource
def load_models():
    return whisper.load_model("tiny")

whisper_model = load_models()

def create_text_watermark(text, video_w, video_h):
    """Creates a transparent image with the text watermark using PIL"""
    # Create a transparent canvas
    img = Image.new('RGBA', (video_w, video_h), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    
    # Try to load a font, fallback to default
    try:
        # You can put a 'font.ttf' file in your folder to customize this
        font = ImageFont.truetype("arial.ttf", 60)
    except:
        font = ImageFont.load_default()
    
    # Calculate text position (Bottom Center with padding)
    # Note: textbbox is the modern way to get text size in Pillow
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    
    x_pos = (video_w - text_w) // 2
    y_pos = video_h - text_h - 150 # 150px from bottom
    
    # Draw Text with a simple black outline for visibility
    shadow_offset = 3
    draw.text((x_pos + shadow_offset, y_pos + shadow_offset), text, font=font, fill="black")
    draw.text((x_pos, y_pos), text, font=font, fill="white")
    
    return np.array(img)

def upload_to_youtube(video_path, title, description):
    flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
    credentials = flow.run_local_server(port=8080) 
    youtube = build("youtube", "v3", credentials=credentials)
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {"title": title, "description": description, "categoryId": "22"},
            "status": {"privacyStatus": "private"}
        },
        media_body=MediaFileUpload(video_path)
    )
    return request.execute()

def render_dynamic_shorts(video_path, moments, branding_config):
    os.makedirs("shorts", exist_ok=True)
    video = VideoFileClip(video_path)
    results = []

    for i, m in enumerate(moments):
        start_t, end_t = m["start"], m["end"]
        if end_t > video.duration: end_t = video.duration
        if start_t >= end_t: continue

        # 1. Cut the clip
        sub = video.subclip(start_t, end_t)
        
        # 2. 9:16 Crop
        w, h = sub.size
        target_ratio = 9 / 16
        if w / h > target_ratio:
            new_w = int(h * target_ratio)
            sub = sub.crop(x1=(w/2 - new_w/2), x2=(w/2 + new_w/2))
        else:
            new_h = int(w / target_ratio)
            sub = sub.crop(y1=(h/2 - new_h/2), y2=(h/2 + new_h/2))
        
        # 3. Resize to HD Shorts
        sub = sub.resize((1080, 1920))
        
        # 4. BRANDING LOGIC
        final_layers = [sub]
        
        if branding_config["type"] == "Text" and branding_config["content"]:
            # Generate Text Image
            txt_img = create_text_watermark(branding_config["content"], 1080, 1920)
            txt_clip = ImageClip(txt_img).set_duration(sub.duration)
            final_layers.append(txt_clip)
            
        elif branding_config["type"] == "Logo" and branding_config["content"]:
            # Process Uploaded Image
            logo = Image.open(branding_config["content"]).convert("RGBA")
            # Resize logo to be 15% of video width
            logo_w = int(1080 * 0.20)
            logo_aspect = logo.width / logo.height
            logo_h = int(logo_w / logo_aspect)
            logo = logo.resize((logo_w, logo_h), Image.Resampling.LANCZOS)
            
            logo_clip = ImageClip(np.array(logo)).set_duration(sub.duration)
            # Position: Top Right with padding
            logo_clip = logo_clip.set_position(("right", "top")).margin(top=50, right=40, opacity=0)
            final_layers.append(logo_clip)

        # 5. Composite and Write
        final_clip = CompositeVideoClip(final_layers)
        out_path = f"shorts/clip_{i+1}.mp4"
        final_clip.write_videofile(out_path, codec="libx264", audio_codec="aac", fps=24, preset="ultrafast", logger=None)
        
        results.append({"path": out_path, "hook": m.get("hook", f"Clip {i+1}"), "dur": int(end_t - start_t)})

    video.close()
    return results

# ================= MAIN UI =================
st.title("🎬 AI Creator OS – Shorts Generator")

# --- SIDEBAR BRANDING SETTINGS ---
st.sidebar.header("🎨 Branding Settings")
branding_option = st.sidebar.radio("Watermark Type", ["None", "Text Name", "Upload Logo"])

branding_config = {"type": "None", "content": None}

if branding_option == "Text Name":
    branding_config["type"] = "Text"
    branding_config["content"] = st.sidebar.text_input("Enter Channel Name", "@MyChannel")
elif branding_option == "Upload Logo":
    branding_config["type"] = "Logo"
    uploaded_logo = st.sidebar.file_uploader("Upload Logo (PNG)", type=["png", "jpg"])
    if uploaded_logo:
        branding_config["content"] = uploaded_logo

# --- MAIN UPLOAD AREA ---
file = st.file_uploader("📤 Upload Video", type=["mp4", "mov"])

if file:
    os.makedirs("uploads", exist_ok=True)
    video_path = f"uploads/{file.name}"
    with open(video_path, "wb") as f:
        f.write(file.getbuffer())

    if st.button("🚀 Generate Shorts"):
        st.session_state.processing_complete = False 
        
        with st.spinner("Transcribing Audio..."):
            clip = VideoFileClip(video_path)
            clip.audio.write_audiofile("temp.wav", logger=None)
            res = whisper_model.transcribe("temp.wav")
            clip.close()

        with st.spinner("Analyzing Viral Moments..."):
            model_name = "gemini-2.5-flash" 
            
            prompt = f"""
            You are an expert video editor. Identify 3 viral moments (15-60s).
            Return JSON only: [{{ "start": 10.5, "end": 40.0, "hook": "Title" }}]
            Transcript: {json.dumps(res["segments"])}
            """
            
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                )
                clean_json = response.text.replace("```json", "").replace("```", "").strip()
                meta = json.loads(clean_json)
            except Exception as e:
                st.error(f"AI Analysis failed: {e}")
                meta = [{"start": 0, "end": 30, "hook": "Clip 1"}]

        with st.spinner("Rendering & Branding..."):
            # Pass the branding config to the render function
            st.session_state.generated_clips = render_dynamic_shorts(video_path, meta, branding_config)
            st.session_state.processing_complete = True
            st.rerun()

# ================= RESULTS SECTION =================
if st.session_state.processing_complete and st.session_state.generated_clips:
    st.success("✅ Generation Complete!")
    st.markdown("---")

    clips = st.session_state.generated_clips
    cols = st.columns(len(clips))
    
    for i, clip in enumerate(clips):
        with cols[i]:
            st.video(clip["path"])
            st.subheader(clip["hook"])
            
            col_dl, col_up = st.columns(2)
            
            with open(clip["path"], "rb") as f:
                col_dl.download_button(
                    label="⬇ Download",
                    data=f,
                    file_name=f"Short_{i+1}.mp4",
                    mime="video/mp4",
                    key=f"dl_btn_{i}"
                )

            if col_up.button("⬆ Upload", key=f"up_btn_{i}"):
                with st.spinner("Uploading..."):
                    try:
                        resp = upload_to_youtube(clip["path"], clip["hook"]+" #shorts", "AI Generated")
                        st.success(f"✅ Uploaded!")
                    except Exception as e:
                        st.error(f"Error: {e}")