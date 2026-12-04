#!/usr/bin/env python3
"""Facts Shorts automation builder — format v4 (2026-12-04).

Format rules:
- FULL-VOICE captions: every spoken word appears on screen, chunked into
  4-6 word pieces, each piece timed to its share of the line (word-count share).
- SPOKEN fact numbers: a short "Fact N." intro plays during the FACT card,
  then the fact content plays over its clip.
- 8 ROTATING FACT-card effects: effect index = video_index % 8, so consecutive
  videos never repeat the same card effect; it repeats only after 8 videos.
- NO HOOK (v4): the best-fact hook segment is CUT. Video opens straight with
  a curious "Kya aapko pata hai?" opener (SSML: pitch +18%, emphasis on
  "pata hai", 300ms pause — jaise kuch bada batane wala ho), over the first
  fact's clip, then numbered facts (Fact 1, 2, 3...). hook_score is still
  used for the TITLE: the best fact's caption becomes the title.
- VOICE: Madhur (hi-IN-MadhurNeural) via free edge-tts at 1.25x. No key,
  no credits. (--tts edge; --tts auto still switches to ElevenLabs if a key
  is set, --tts elevenlabs forces Ajay.) Fact lines get a light pitch lift
  (+6%) via SSML on edge-tts only, so the delivery sounds livelier, not flat.
- WATERMARK: channel name drifts diagonally (top-left -> bottom-right ->
  top-left) for the whole video, subtle 40% opacity so it never blocks
  the video. Set CHANNEL_NAME below, or the CHANNEL_NAME env var, or
  --watermark. Empty = no watermark.
- Length 15-30s, 3-5 facts per video, native vertical Pexels clips only
  (no blur-fill, no loop, each frame used once), crf 18.
- FILENAMES: video file ka naam hi SEO title hai —
  'Video N | <best fact> 😱 ... #tags.mp4' (| Windows ke liye '-' ban jata
  hai, baaki sab same). Upload pack me title NAHI hota, sirf description +
  hashtags. Har video ka naam unique rehta hai (Video N alag hota hai).

Bank schema: {"facts": [{"id", "text_hi", "caption", "clip", "clip_dur",
"source", "category", "hook_score", optional "crop": true}]}
  text_hi: Devanagari, one sentence, 10-16 words. caption: full Roman
  transliteration of text_hi (same words). clip: Pexels video id, native
  vertical 9:16, >=10s preferred. crop: true if the clip is landscape and
  must be centre-cropped to 9:16 (no blur). hook_score: 1-5, 5 = best hook.

TTS backends (--tts): auto (ElevenLabs REST if ELEVENLABS_API_KEY is set,
else edge-tts), elevenlabs, edge, reuse (--audio-dir with pre-made mp3s:
opener.mp3, intro1.mp3, f1.mp3, intro2.mp3, f2.mp3, ..., cta.mp3).
"""
import argparse, json, math, os, random, re, subprocess, sys, time, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
FONT = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
W, H = 1080, 1920
GOLD = (255, 215, 0, 255)
WHITE = (255, 255, 255, 255)
AJAY = "YBBkra773die41zqs6qu"
SPEED = 1.25

# Watermark: channel name "Secret Fact" set hai. Badalna ho to yahan badlo.
# Naam poori video me diagonal (top-left se bottom-right, phir wapas) ghumta
# rahega, halki transparency ke saath.
CHANNEL_NAME = "Secret Fact"

EFFECTS = [
    ("zoom-in",     "zoompan=z='1+0.10*on/{n}':d={f}:s=1080x1920:fps=30"),
    ("zoom-out",    "zoompan=z='1.12-0.10*on/{n}':d={f}:s=1080x1920:fps=30"),
    ("pan-left",    "zoompan=z='1.15':x='(iw-iw/zoom)*on/{n}':y='(ih-ih/zoom)/2':d={f}:s=1080x1920:fps=30"),
    ("pan-right",   "zoompan=z='1.15':x='(iw-iw/zoom)*(1-on/{n})':y='(ih-ih/zoom)/2':d={f}:s=1080x1920:fps=30"),
    ("fade-in",     "fade=t=in:st=0:d=0.6"),
    ("slide-up",    "zoompan=z='1.15':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*(1-on/{n})':d={f}:s=1080x1920:fps=30"),
    ("pulse",       "zoompan=z='1+0.06*sin(3.14159*on/{n})':d={f}:s=1080x1920:fps=30"),
    ("zoom-slow",   "zoompan=z='1+0.05*on/{n}':d={f}:s=1080x1920:fps=30,fade=t=in:st=0:d=0.5"),
]

def run(cmd, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"FAILED: {' '.join(cmd)}\n{r.stderr[-1500:]}")
    return r

def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path])
    return float(r.stdout.strip())

def download_pexels(clip_id, out):
    if os.path.exists(out) and probe(out) > 0:
        return out
    url = f"https://www.pexels.com/download/video/{clip_id}/"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(out, "wb") as f:
        f.write(resp.read())
    return out

# ---------------- TTS ----------------
def tts_elevenlabs_rest(text, out, key, voice=AJAY, model="eleven_v4"):
    body = json.dumps({"text": text, "model_id": model,
                       "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}}).encode()
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
        data=body, headers={"xi-api-key": key, "Content-Type": "application/json",
                            "Accept": "audio/mpeg"})
    with urllib.request.urlopen(req, timeout=180) as resp, open(out, "wb") as f:
        f.write(resp.read())
    return out

def tts_edge(text, out, voice="hi-IN-MadhurNeural", tries=3):
    """Free Madhur voice. Microsoft ka free endpoint kabhi-kabhi beech me
    connection kaat deta hai (rate-limit / datacenter IP) — isliye 3 baar
    retry, har baar thoda lamba wait (10s, phir 20s). Khaali file bhi fail
    mani jati hai."""
    last_err = None
    for attempt in range(1, tries + 1):
        try:
            run(["edge-tts", "--voice", voice, "--text", text, "--write-media", out])
            if os.path.exists(out) and os.path.getsize(out) > 0:
                return out
            raise RuntimeError("edge-tts ne khaali file banayi")
        except Exception as e:
            last_err = e
            if attempt < tries:
                wait = 10 * attempt
                print(f"edge-tts try {attempt} fail, {wait}s ruk kar dobara... ({str(e)[:200]})")
                time.sleep(wait)
    raise RuntimeError(f"edge-tts {tries} baar fail: {last_err}")

def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;").replace("'", "&apos;"))

def curious_opener_ssml():
    """'Kya aapko pata hai?' — curiosity wali delivery, normal flat nahi.
    Pitch upar (+18%), 'pata hai' par zor, phir 300ms ka pause — jaise
    kuch bada batane wala ho. Sirf edge-tts (SSML) ke liye; baaki backends
    plain text bolte hain."""
    return ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            'xml:lang="hi-IN"><voice name="hi-IN-MadhurNeural">'
            '<prosody pitch="+18%" rate="-5%">Kya aapko '
            '<emphasis level="strong">pata hai</emphasis>?</prosody>'
            '<break time="300ms"/></voice></speak>')

def lively_ssml(text):
    """Fact lines ke liye halka pitch lift (+6%) — delivery flat na lage,
    thodi zinda lage. SSML sirf edge-tts pe chalta hai."""
    return ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            'xml:lang="hi-IN"><voice name="hi-IN-MadhurNeural">'
            f'<prosody pitch="+6%">{_xml_escape(text)}</prosody>'
            '</voice></speak>')

def speed_up(src, out):
    run(["ffmpeg", "-v", "error", "-i", src, "-af", f"atempo={SPEED}",
         "-c:a", "libmp3lame", "-q:a", "3", out, "-y"])
    return out

def make_voice_lines(lines, workdir, tts, key, audio_dir=None):
    """lines: list of (name, text) or (name, text, ssml). SSML sirf edge-tts
    pe use hota hai (expression ke liye); baaki backends plain text bolte hain.
    Returns {name: sped_mp3_path}."""
    os.makedirs(workdir, exist_ok=True)
    out = {}
    for item in lines:
        name, text = item[0], item[1]
        ssml = item[2] if len(item) > 2 else None
        raw = os.path.join(workdir, f"{name}_raw.mp3")
        sped = os.path.join(workdir, f"{name}.mp3")
        if audio_dir:
            src = os.path.join(audio_dir, f"{name}.mp3")
            if not os.path.exists(src):
                raise FileNotFoundError(f"reuse audio missing: {src}")
            raw = src
        elif tts == "elevenlabs":
            tts_elevenlabs_rest(text, raw, key)
        elif tts == "edge":
            tts_edge(ssml if ssml else text, raw)
            time.sleep(2)  # free endpoint ko rate-limit se bachane ke liye
        else:
            raise ValueError(f"unknown tts backend: {tts}")
        speed_up(raw, sped)
        out[name] = sped
        print(f"voice {name}: {probe(sped):.2f}s")
    return out

# ---------------- Graphics (same pro style as Shorts 03) ----------------
def _font(sz):
    from PIL import ImageFont
    return ImageFont.truetype(FONT, sz)

def make_caption_png(words, hi_idx, out, y=1440):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fs = 76
    def tw(s, f):
        b = d.textbbox((0, 0), s, font=f)
        return b[2] - b[0]
    while fs > 40:
        f = _font(fs)
        total = sum(tw(w, f) for w in words) + 28 * (len(words) - 1)
        if total <= 980:
            break
        fs -= 4
    f = _font(fs)
    widths = [tw(w, f) for w in words]
    total = sum(widths) + 28 * (len(words) - 1)
    x = (W - total) // 2
    asc, desc = f.getmetrics()
    th = asc + desc
    d.rounded_rectangle([x - 30, y - 16, x + total + 30, y + th + 16],
                        radius=26, fill=(0, 0, 0, 130))
    sw = max(3, fs // 15)
    for i, w in enumerate(words):
        col = GOLD if i == hi_idx else WHITE
        d.text((x, y), w, font=f, fill=col, stroke_width=sw, stroke_fill=(0, 0, 0, 255))
        x += widths[i] + 28
    img.save(out)

def chunk_caption(caption, max_words=6):
    """Split full caption text into <=max_words chunks, preferring breaks
    after punctuation. Returns list of word-lists; every word appears once."""
    words = caption.split()
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or re.search(r"[!?.,\u2014]$", w):
            if len(cur) >= 3 or w == words[-1]:
                chunks.append(cur)
                cur = []
    if cur:
        if chunks and len(cur) < 3:
            chunks[-1].extend(cur)
        else:
            chunks.append(cur)
    return chunks

def make_fact_card(n, sub, out):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    f_big = _font(210)
    t = f"FACT {n}"
    b = d.textbbox((0, 0), t, font=f_big)
    d.text(((W - (b[2] - b[0])) // 2, 780), t, font=f_big, fill=(255, 215, 0))
    d.rectangle([(W - 320) // 2, 1060, (W + 320) // 2, 1072], fill=(255, 215, 0))
    f_sub = _font(64)
    b2 = d.textbbox((0, 0), sub, font=f_sub)
    d.text(((W - (b2[2] - b2[0])) // 2, 1120), sub, font=f_sub, fill=(255, 255, 255))
    img.save(out)

def card_video(card_png, effect_idx, dur, out):
    name, tmpl = EFFECTS[effect_idx % len(EFFECTS)]
    frames = max(15, int(round(dur * 30)))
    n = frames - 1
    vf = tmpl.format(n=n, f=frames)
    if "zoompan" not in vf:
        vf = f"{vf},fps=30,format=yuv420p"
        cmd = ["ffmpeg", "-v", "error", "-loop", "1", "-i", card_png,
               "-vf", vf, "-t", str(dur), "-c:v", "libx264", "-crf", "18",
               "-preset", "medium", "-pix_fmt", "yuv420p", "-r", "30", "-an", out, "-y"]
    else:
        cmd = ["ffmpeg", "-v", "error", "-loop", "1", "-i", card_png,
               "-vf", vf, "-t", str(dur), "-c:v", "libx264", "-crf", "18",
               "-preset", "medium", "-pix_fmt", "yuv420p", "-r", "30", "-an", out, "-y"]
    run(cmd)
    return name

def clip_segment(src, start, dur, out, crop=False):
    """Trim [start, start+dur) to 1080x1920. If the source runs out before
    dur, freeze the last frame for the shortfall (keeps A/V sync, no loop)."""
    src_dur = probe(src)
    if start >= src_dur:
        raise ValueError(f"clip {src} too short: start {start}s >= duration {src_dur:.1f}s")
    vf = "crop=608:1080:656:0,scale=1080:1920,fps=30,format=yuv420p" if crop \
        else "scale=1080:1920,fps=30,format=yuv420p"
    avail = src_dur - start
    if avail < dur:
        vf += f",tpad=stop_mode=clone:stop_duration={dur - avail:.2f}"
        print(f"note: {os.path.basename(src)} short by {dur - avail:.2f}s, freezing last frame")
    run(["ffmpeg", "-v", "error", "-ss", str(start), "-i", src, "-t", str(dur),
         "-vf", vf, "-c:v", "libx264", "-crf", "18", "-preset", "medium",
         "-an", out, "-y"])

def apply_watermark(src, dst, text, workdir):
    """Moving watermark: channel name drifts diagonally from top-left to
    bottom-right and back again, for the whole video (screensaver style).
    Kept subtle on purpose — white at 40% opacity with a thin dark border
    and no background box — so it never blocks the video or the captions.
    Empty text = returns src unchanged."""
    if not text:
        return src
    tf = os.path.join(workdir, "watermark.txt")
    open(tf, "w", encoding="utf-8").write(text)
    # Diagonal ping-pong: one full TL -> BR -> TL trip takes 20s.
    # (0.5-0.5*cos) starts at 0 (top-left) and eases at both corners.
    x = "40+(w-text_w-80)*(0.5-0.5*cos(2*PI*t/20))"
    y = "40+(h-text_h-80)*(0.5-0.5*cos(2*PI*t/20))"
    run(["ffmpeg", "-v", "error", "-i", src,
         "-vf", f"drawtext=textfile='{tf}':fontfile={FONT}:fontsize=40:fontcolor=white@0.40:borderw=2:bordercolor=black@0.50:x='{x}':y='{y}'",
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
         "-c:a", "copy", dst, "-y"])
    return dst

# ---------------- One video ----------------
def build_one(spec, workdir, tts, key, audio_dir, effect_idx, out_mp4, watermark=""):
    """spec: {facts:[{id,text_hi,caption,clip,clip_dur,crop,card_sub}],
    cta:{text_hi,caption,clip,clip_start}}
    (v4: NO hook. Video opens with a curious 'Kya aapko pata hai?' opener
    over the first fact's clip, then [FACT card + fact clip] x nf, then CTA.)"""
    os.makedirs(workdir, exist_ok=True)
    stock = os.path.join(workdir, "stock")
    os.makedirs(stock, exist_ok=True)
    facts = spec["facts"]

    # 1) TTS: curious opener + per-fact intro ("Fact N.") + fact content + CTA
    lines = [("opener", "क्या आपको पता है?", curious_opener_ssml()),
             ("cta", spec["cta"]["text_hi"], None)]
    for i, fc in enumerate(facts, 1):
        lines.append((f"intro{i}", f"Fact {i}.", None))
        lines.append((f"f{i}", fc["text_hi"], lively_ssml(fc["text_hi"])))
    voice = make_voice_lines(lines, os.path.join(workdir, "voice"), tts, key, audio_dir)

    # 2) Length check: 15-30s. Drop facts from the end (min 3) if over 30s.
    def total_dur(nf):
        t = probe(voice["opener"]) + probe(voice["cta"])
        for i in range(1, nf + 1):
            t += probe(voice[f"intro{i}"]) + probe(voice[f"f{i}"])
        return t
    nf = len(facts)
    while nf > 3 and total_dur(nf) > 30.0:
        nf -= 1
        print(f"length: dropping to {nf} facts (total was over 30s)")
    facts = facts[:nf]
    total = total_dur(nf)
    print(f"video: {nf} facts, total voice {total:.2f}s, effect {EFFECTS[effect_idx % 8][0]}")
    if total > 30.5 or total < 14.0:
        print(f"WARNING: total {total:.2f}s outside 15-30s target")

    # 3) Download clips
    clips = {}
    for key_name, seg in [("cta", spec["cta"])] + \
            [(f"f{i}", fc) for i, fc in enumerate(facts, 1)]:
        cid = seg["clip"]
        path = os.path.join(stock, f"{cid}.mp4")
        download_pexels(cid, path)
        clips[key_name] = path

    # 4) Timeline: opener (first fact's clip) -> [card(intro) + fact clip] x nf -> CTA clip
    segs, audios, overlays = [], [], []
    t = 0.0
    # opener segment: first fact's clip, from the start
    opener_dur = probe(voice["opener"])
    clip_segment(clips["f1"], 0, opener_dur,
                 os.path.join(workdir, "seg_opener.mp4"), facts[0].get("crop", False))
    segs.append("seg_opener.mp4")
    audios.append(voice["opener"])
    # opener captions: "Kya Aapko Pata Hai?" (full-voice rule: har bola hua shabd)
    opener_caption = "Kya Aapko Pata Hai?"
    words = opener_caption.split()
    ct = t
    for ci, chunk in enumerate(chunk_caption(opener_caption)):
        cd = opener_dur * len(chunk) / len(words)
        png = os.path.join(workdir, f"cap_opener{ci}.png")
        make_caption_png(chunk, len(chunk) // 2, png)
        overlays.append((png, ct + 0.05, ct + cd - 0.05))
        ct += cd
    t += opener_dur

    for i, fc in enumerate(facts, 1):
        intro_dur = probe(voice[f"intro{i}"])
        fact_dur = probe(voice[f"f{i}"])
        # FACT card (duration = intro duration, effect rotates per video)
        sub = fc.get("card_sub") or fc["id"].replace("_", " ").upper()
        card_png = os.path.join(workdir, f"fact{i}.png")
        make_fact_card(i, sub, card_png)
        eff = card_video(card_png, effect_idx, intro_dur, os.path.join(workdir, f"card{i}.mp4"))
        print(f"fact {i}: card effect {eff}, {intro_dur:.2f}s")
        segs.append(f"card{i}.mp4")
        audios.append(voice[f"intro{i}"])
        t += intro_dur
        # fact clip: fact 1 continues its clip right after the opener window
        start = fc.get("clip_start", 0)
        if i == 1:
            start = opener_dur
        clip_segment(clips[f"f{i}"], start, fact_dur, os.path.join(workdir, f"seg_f{i}.mp4"),
                     fc.get("crop", False))
        segs.append(f"seg_f{i}.mp4")
        audios.append(voice[f"f{i}"])
        # fact captions (full text, chunked, timed by word share)
        words = fc["caption"].split()
        chunks = chunk_caption(fc["caption"])
        ct = t
        for ci, chunk in enumerate(chunks):
            cd = fact_dur * len(chunk) / len(words)
            png = os.path.join(workdir, f"cap_f{i}_{ci}.png")
            make_caption_png(chunk, len(chunk) // 2, png)
            overlays.append((png, ct + 0.05, ct + cd - 0.05))
            ct += cd
        t += fact_dur

    # CTA over last fact's clip tail (continues right where its segment ended)
    cta_dur = probe(voice["cta"])
    last = facts[-1]
    cta_start = spec["cta"].get("clip_start")
    if cta_start is None:
        cta_start = last.get("clip_start", 0) + probe(voice[f"f{len(facts)}"])
    clip_segment(clips["cta"], cta_start, cta_dur, os.path.join(workdir, "seg_cta.mp4"),
                 spec["cta"].get("crop", False))
    segs.append("seg_cta.mp4")
    audios.append(voice["cta"])
    words = spec["cta"]["caption"].split()
    ct = t
    for ci, chunk in enumerate(chunk_caption(spec["cta"]["caption"])):
        cd = cta_dur * len(chunk) / len(words)
        png = os.path.join(workdir, f"cap_cta{ci}.png")
        make_caption_png(chunk, len(chunk) // 2, png)
        overlays.append((png, ct + 0.05, ct + cd - 0.05))
        ct += cd
    t += cta_dur

    # 5) Concat video segments, concat audio, overlay captions
    with open(os.path.join(workdir, "seglist.txt"), "w") as f:
        for s in segs:
            # concat demuxer resolves list entries relative to the list file,
            # so entries must be relative to workdir, not to the shell cwd
            f.write(f"file '{os.path.relpath(os.path.join(workdir, s), workdir)}'\n")
    run(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", os.path.join(workdir, "seglist.txt"), "-c", "copy",
         os.path.join(workdir, "video_nocap.mp4"), "-y"], check=True)
    with open(os.path.join(workdir, "audiolist.txt"), "w") as f:
        for a in audios:
            f.write(f"file '{os.path.relpath(a, workdir)}'\n")
    run(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", os.path.join(workdir, "audiolist.txt"), "-c:a", "aac", "-b:a", "160k",
         os.path.join(workdir, "voice_full.m4a"), "-y"], check=True)

    inputs = ["-i", os.path.join(workdir, "video_nocap.mp4"),
              "-i", os.path.join(workdir, "voice_full.m4a")]
    for png, _, _ in overlays:
        inputs += ["-i", png]
    fc_parts, last_v = [], "0:v"
    for k, (png, s, e) in enumerate(overlays):
        out_v = f"v{k + 1}"
        fc_parts.append(f"[{last_v}][{k + 2}:v]overlay=0:0:enable='between(t,{s:.2f},{e:.2f})'[{out_v}]")
        last_v = out_v
    run(["ffmpeg", "-v", "error"] + inputs +
        ["-filter_complex", ";".join(fc_parts),
         "-map", f"[{last_v}]", "-map", "1:a",
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-t", f"{t:.2f}",
         "-movflags", "+faststart", out_mp4, "-y"], check=True)
    if watermark:
        wm = os.path.join(workdir, "video_wm.mp4")
        apply_watermark(out_mp4, wm, watermark, workdir)
        os.replace(wm, out_mp4)
        print(f"watermark: '{watermark}' drifting diagonally")
    print(f"BUILT {out_mp4}: {t:.2f}s, {os.path.getsize(out_mp4) / 1e6:.1f} MB")
    return {"duration": t, "facts": nf, "effect": EFFECTS[effect_idx % 8][0]}

def _yt_len(s):
    """YouTube title length: astral emoji (😱) count as 2 chars (UTF-16 units)."""
    return len(s.encode("utf-16-le")) // 2

CATEGORY_TAGS = {
    "animals": "#AnimalFacts",
    "space": "#SpaceFacts",
    "food": "#FoodFacts",
    "history": "#HistoryFacts",
    "body": "#BodyFacts",
    "nature": "#NatureFacts",
    "science": "#ScienceFacts",
}

def seo_title(vid_no, best_fact):
    """YouTube title, SEO-friendly — sab kuch title me hi:
    'Video N | <best fact hook> 😱 ... #tags'
    N = video number (Video 1, Video 2... continue). Tags: 2 fixed
    (#AmazingFacts, #HindiFacts) + #Shorts + category tag (jaise #FoodFacts).
    YouTube titles max 100 chars — zyada ho to trim karte hain: pehle
    'Amazing Facts Hindi' suffix, phir 4th hashtag, phir core ke aakhri words."""
    words = best_fact["caption"].split()
    core = " ".join(words[:6]).rstrip("—-–,.!? ")
    # Core aadha phrase par na kate (jaise "...gene ka" ya "...aur") — aakhri
    # shabd postposition/conjunction ho to hata do, kam se kam 3 shabd rakho.
    _STOP = {"ka", "ki", "ke", "se", "par", "aur", "mein", "me", "ne", "ko",
             "bhi", "tak", "sa", "per", "ya"}
    while (len(core.split()) > 3
           and core.split()[-1].lower().rstrip("—-–,.!? ") in _STOP):
        core = " ".join(core.split()[:-1]).rstrip("—-–,.!? ")
    tags = ["#AmazingFacts", "#HindiFacts", "#Shorts"]
    cat_tag = CATEGORY_TAGS.get((best_fact.get("category") or "").lower())
    tags.append(cat_tag or "#ViralFacts")

    def build(core, suffix, tags):
        t = f"Video {vid_no} | {core} 😱"
        if suffix:
            t += f" | {suffix}"
        return t + " " + " ".join(tags)

    title = build(core, "Amazing Facts Hindi", tags)
    if _yt_len(title) > 100:
        title = build(core, "", tags)
    if _yt_len(title) > 100:
        title = build(core, "", tags[:3])
    while _yt_len(title) > 100 and len(core.split()) > 3:
        core = " ".join(core.split()[:-1]).rstrip("—-–,.!? ")
        title = build(core, "", tags[:3])
    return title

def title_filename(title):
    """Video file ka naam = SEO title hi (upload pack me title NAHI hota).
    Windows me ye characters file naam me allowed nahi: < > : " / \\ | ? *
    — inhe '-' se badlo, taaki file kahin bhi (PC/phone/Drive) save ho sake.
    Baaki sab same rehta hai — hashtags aur emoji bhi. YouTube upload karte
    waqt title apne aap yahi bhar jata hai."""
    bad = '<>:"/\\|?*'
    name = "".join("-" if ch in bad else ch for ch in title)
    name = " ".join(name.split())  # double spaces hatao
    return name.strip().rstrip(". ") + ".mp4"

def upload_pack(spec, nf, out_txt):
    lines = ["Description:"]
    lines.append("क्या आप जानते हैं? 🤯")
    emojis = ["👑", "🪐", "🌳", "🦁", "🚀", "🍯"]
    for i, fc in enumerate(spec["facts"][:nf]):
        lines.append(f"{emojis[i % len(emojis)]} {fc['text_hi']}")
    lines.append("कौन सा फैक्ट सबसे ज़्यादा हैरान करने वाला था? कमेंट में बताओ! 👇")
    lines.append("ऐसे ही मज़ेदार फैक्ट्स के लिए फॉलो करो! 🔔")
    lines += ["", "Hashtags:",
              "#AmazingFacts #HindiFacts #KyaAapJanteHain #FactsShorts #ViralShorts #HindiShorts #DidYouKnow"]
    open(out_txt, "w").write("\n".join(lines) + "\n")

def pick_video_facts(bank, used, rng):
    avail = [f for f in bank["facts"] if f["id"] not in used]
    if len(avail) < 5:
        used.clear()
        avail = list(bank["facts"])
    rng.shuffle(avail)
    return avail[:5], used

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="facts_bank.json")
    ap.add_argument("--state", default="state.json")
    ap.add_argument("--out", default="out")
    ap.add_argument("--spec", help="single-video spec JSON (facts/cta with clips)")
    ap.add_argument("--videos", type=int, default=1, help="videos to build in daily mode")
    ap.add_argument("--tts", default="auto", choices=["auto", "elevenlabs", "edge", "reuse"])
    ap.add_argument("--audio-dir", help="pre-made mp3s for reuse mode")
    ap.add_argument("--effect", type=int, default=None, help="force FACT-card effect 0-7")
    ap.add_argument("--speed", type=float, default=1.25, help="voice speed-up factor (default 1.25)")
    ap.add_argument("--watermark", default=None, help="channel name for the moving watermark (default: CHANNEL_NAME env var, else the CHANNEL_NAME constant in this file; empty = no watermark)")
    ap.add_argument("--date", default=None, help="YYYYMMDD label (default: today)")
    args = ap.parse_args()

    tts = args.tts
    key = os.environ.get("ELEVENLABS_API_KEY", "")
    if tts == "auto":
        tts = "elevenlabs" if key else "edge"
        print(f"TTS backend: {tts}" + (" (no ElevenLabs key, using free edge-tts)" if tts == "edge" else ""))
    if tts == "reuse" and not args.audio_dir:
        ap.error("--audio-dir is required with --tts reuse")

    os.makedirs(args.out, exist_ok=True)
    global SPEED
    SPEED = args.speed
    watermark = args.watermark or os.environ.get("CHANNEL_NAME", "") or CHANNEL_NAME
    if watermark:
        print(f"watermark on: '{watermark}'")
    import datetime
    datestr = args.date or datetime.date.today().strftime("%Y%m%d")

    if args.spec:
        spec = json.load(open(args.spec))
        if "hook" in spec:  # purane spec JSONs me hook hota tha — ab wo Fact 1 ban jata hai
            spec["facts"] = [spec.pop("hook")] + spec["facts"]
        effect = args.effect if args.effect is not None else 1
        info = build_one(spec, os.path.join(args.out, "work"), tts, key,
                         args.audio_dir, effect,
                         os.path.join(args.out, os.path.basename(args.spec).replace(".json", ".mp4")),
                         watermark)
        upload_pack(spec, info["facts"],
                    os.path.join(args.out, "upload_pack.txt"))
        print(json.dumps(info, indent=1))
        return

    bank = json.load(open(args.bank))
    state = json.load(open(args.state)) if os.path.exists(args.state) else \
        {"used": [], "total_videos": 0}
    rng = random.Random(f"{datestr}-{state['total_videos']}")
    manifest = []
    first_vid = state["total_videos"]
    for slot in range(args.videos):
        cands, used = pick_video_facts(bank, state["used"], rng)
        # v4: NO HOOK — saare 5 facts numbered hote hain (Fact 1..5).
        # Title ab bhi sabse best fact (highest hook_score) se banta hai.
        cta = {"text_hi": "कौन सा फैक्ट सबसे ज़्यादा हैरान करने वाला था? कमेंट में बताओ!",
               "caption": "Kaunsa Fact Sabse Zyada Hairaan Karne Wala Tha? Comment Mein Batao!",
               "clip": cands[-1]["clip"], "crop": cands[-1].get("crop", False)}
        facts = []
        for fc in cands:
            f = dict(fc)
            f["clip_start"] = 0.0
            facts.append(f)
        spec = {"facts": facts, "cta": cta}
        vid_idx = state["total_videos"] + slot
        effect = args.effect if args.effect is not None else vid_idx % 8
        work = os.path.join(args.out, f"work_{datestr}_{slot + 1}")
        # Pehle temp naam se banao, phir SEO title wala naam do (title ko
        # final facts chahiye hote hain, jo build ke baad hi pata chalte hain).
        tmp_mp4 = os.path.join(args.out, f"facts_shorts_{datestr}_{vid_idx + 1}.mp4")
        info = build_one(spec, work, tts, key, None, effect, tmp_mp4, watermark)
        used_facts = [f["id"] for f in spec["facts"][:info["facts"]]]
        state["used"].extend(used_facts)
        best = max(spec["facts"][:info["facts"]], key=lambda f: f.get("hook_score", 3))
        title = seo_title(vid_idx + 1, best)
        out_mp4 = os.path.join(args.out, title_filename(title))
        os.replace(tmp_mp4, out_mp4)
        upload_pack(spec, info["facts"],
                    os.path.join(args.out, f"upload_pack_{datestr}_{vid_idx + 1}.txt"))
        manifest.append({"file": os.path.basename(out_mp4), "title": title, **info,
                         "facts": used_facts, "effect": info["effect"]})
        print(f"video {slot + 1}/{args.videos} done: {title}")
    state["total_videos"] += args.videos
    state["last_run"] = datestr
    json.dump(state, open(args.state, "w"), indent=1, ensure_ascii=False)
    json.dump(manifest, open(os.path.join(args.out, f"manifest_{datestr}_{first_vid + 1}_to_{state['total_videos']}.json"), "w"),
              indent=1, ensure_ascii=False)
    print(f"ALL DONE: {args.videos} videos in {args.out}")

if __name__ == "__main__":
    main()
