import os
import random
import aiohttp

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter
    _HAS_PIL = True
    _RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
except Exception:
    _HAS_PIL = False
    _RESAMPLE = None


def _load_font(size: int, bold: bool = True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf" if bold else "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _text_w(draw, text: str, font) -> int:
    try:
        bb = draw.textbbox((0, 0), text, font=font)
        return int(bb[2] - bb[0])
    except Exception:
        try:
            return int(draw.textsize(text, font=font)[0])
        except Exception:
            return len(text) * 10


def _safe_pil_text(text: str, fallback: str = "Sarkar") -> str:
    t = str(text or "")
    for a, b in (("–", "-"), ("—", "-"), ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("•", "-")):
        t = t.replace(a, b)
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in t)
    cleaned = " ".join(cleaned.split()).strip()
    if sum(ch.isalnum() for ch in cleaned) < 2:
        return fallback
    return cleaned


def _fit_text(draw, text: str, font, max_w: int) -> str:
    t = (text or "").strip()
    if not t:
        return ""
    if _text_w(draw, t, font) <= max_w:
        return t
    while len(t) > 3 and _text_w(draw, t + "...", font) > max_w:
        t = t[:-1]
    return t + "..."


async def download_image(url: str, out_path: str) -> str:
    if not url:
        return ""
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
                if resp.status != 200:
                    return ""
                data = await resp.read()
                if len(data) < 800:
                    return ""
                with open(out_path, "wb") as f:
                    f.write(data)
                return out_path
    except Exception:
        return ""


def _make_studio_bg(w: int = 1280, h: int = 720):
    bg = Image.new("RGBA", (w, h), (12, 10, 8, 255))
    d = ImageDraw.Draw(bg)
    # Subtle vertical curtain ribs
    for x in range(0, w, 28):
        tone = 16 if (x // 28) % 2 == 0 else 10
        d.rectangle([x, 0, x + 22, h], fill=(tone + 8, tone + 2, tone - 2, 255))
    # Warm golden studio glow layer
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([140, 20, 620, 480], fill=(225, 145, 32, 65))
    gd.ellipse([660, 20, 1140, 480], fill=(225, 145, 32, 60))
    gd.ellipse([360, 120, 920, 560], fill=(255, 175, 55, 42))
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    bg = Image.alpha_composite(bg, glow)
    # Outer dark-gold border
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle([14, 14, w - 14, h - 14], radius=24, outline=(218, 158, 56, 95), width=2)
    return bg


def _draw_user_silhouette(size: int):
    img = Image.new("RGBA", (size, size), (14, 14, 16, 255))
    d = ImageDraw.Draw(img)
    cx = size // 2
    r_head = int(size * 0.14)
    d.ellipse([cx - r_head, int(size * 0.24), cx + r_head, int(size * 0.24) + 2 * r_head], outline=(242, 242, 242, 255), width=max(8, size // 28))
    d.arc([int(size * 0.24), int(size * 0.54), int(size * 0.76), int(size * 0.96)], start=190, end=350, fill=(242, 242, 242, 255), width=max(8, size // 28))
    return img


def _draw_vinyl_icon(size: int):
    img = Image.new("RGBA", (size, size), (16, 13, 10, 255))
    d = ImageDraw.Draw(img)
    for frac, alpha in ((0.44, 70), (0.36, 55), (0.28, 70), (0.20, 50)):
        r = int(size * frac)
        c = size // 2
        d.ellipse([c - r, c - r, c + r, c + r], outline=(235, 175, 70, alpha), width=3)
    c = size // 2
    d.ellipse([c - 44, c - 44, c + 44, c + 44], fill=(218, 155, 48, 255))
    d.ellipse([c - 12, c - 12, c + 12, c + 12], fill=(16, 13, 10, 255))
    return img


def _paste_gold_circle(canvas, src_img, cx: int, cy: int, radius: int):
    # Outer glow ring
    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([cx - radius - 18, cy - radius - 18, cx + radius + 18, cy + radius + 18], fill=(245, 178, 56, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(14))
    canvas.alpha_composite(glow)

    d = ImageDraw.Draw(canvas)
    d.ellipse([cx - radius - 10, cy - radius - 10, cx + radius + 10, cy + radius + 10], fill=(238, 176, 62, 255))
    d.ellipse([cx - radius - 4, cy - radius - 4, cx + radius + 4, cy + radius + 4], fill=(18, 14, 10, 255))

    diam = radius * 2
    fitted = ImageOps.fit(src_img.convert("RGBA"), (diam, diam), method=_RESAMPLE)
    mask = Image.new("L", (diam, diam), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, diam, diam], fill=255)
    canvas.paste(fitted, (cx - radius, cy - radius), mask)


def render_player_card(
    out_path: str,
    title: str,
    subtitle: str,
    duration_str: str,
    by_name: str,
    track_img_path: str = "",
    user_img_path: str = "",
    badge_text: str = "STREAMING",
    pos_str: str = "00:00",
    progress: float = 0.08,
):
    if not _HAS_PIL:
        return None
    try:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        canvas = _make_studio_bg(1280, 720)
        d = ImageDraw.Draw(canvas)

        # Gold connector beam between both circles
        d.line([(500, 240), (780, 240)], fill=(230, 168, 60, 120), width=4)
        f_badge = _load_font(20, True)
        bw = _text_w(d, badge_text, f_badge)
        d.rounded_rectangle([640 - bw // 2 - 22, 222, 640 + bw // 2 + 22, 258], radius=18, fill=(24, 19, 13, 245), outline=(230, 168, 60, 220), width=2)
        d.text((640 - bw // 2, 228), badge_text, font=f_badge, fill=(248, 200, 96, 255))

        # Left circle: song thumbnail or vinyl icon
        left_img = None
        if track_img_path and os.path.exists(track_img_path):
            try:
                left_img = Image.open(track_img_path)
            except Exception:
                left_img = None
        if left_img is None:
            left_img = _draw_vinyl_icon(360)
        _paste_gold_circle(canvas, left_img, 360, 240, 152)

        # Right circle: requester DP or white silhouette
        right_img = None
        if user_img_path and os.path.exists(user_img_path):
            try:
                right_img = Image.open(user_img_path)
            except Exception:
                right_img = None
        if right_img is None:
            right_img = _draw_user_silhouette(360)
        _paste_gold_circle(canvas, right_img, 920, 240, 152)

        # Tiny labels under circles
        f_lbl = _load_font(18, True)
        d.rounded_rectangle([295, 405, 425, 434], radius=12, fill=(238, 176, 62, 235))
        d.text((314, 410), "NOW PLAY", font=f_lbl, fill=(18, 14, 10, 255))
        req_lbl = _fit_text(d, _safe_pil_text(by_name, "USER").upper()[:12], f_lbl, 160)
        rw = _text_w(d, req_lbl, f_lbl)
        d.rounded_rectangle([920 - rw // 2 - 18, 405, 920 + rw // 2 + 18, 434], radius=12, fill=(238, 176, 62, 235))
        d.text((920 - rw // 2, 410), req_lbl, font=f_lbl, fill=(18, 14, 10, 255))

        # Bottom glassmorphic player panel
        panel = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        pd = ImageDraw.Draw(panel)
        pd.rounded_rectangle([84, 466, 1196, 676], radius=24, fill=(18, 14, 10, 220), outline=(228, 168, 60, 210), width=3)
        canvas.alpha_composite(panel)
        d = ImageDraw.Draw(canvas)

        f_title = _load_font(34, True)
        f_sub = _load_font(22, False)
        f_time = _load_font(19, True)
        d.text((130, 494), _fit_text(d, _safe_pil_text(title, "Sarkar Music"), f_title, 720), font=f_title, fill=(255, 252, 244, 255))
        d.text((130, 540), _fit_text(d, subtitle or "Sarkar Music & Soundboard", f_sub, 680), font=f_sub, fill=(238, 182, 76, 255))

        # Golden waveform equalizer bars on right
        rng = random.Random(title or "sarkar")
        bx = 885
        for _ in range(26):
            bh = rng.randint(14, 62)
            d.rounded_rectangle([bx, 558 - bh, bx + 6, 558], radius=3, fill=(242, 184, 72, 230))
            bx += 11

        # Progress bar
        px1, px2, py = 130, 1150, 594
        d.rounded_rectangle([px1, py, px2, py + 7], radius=4, fill=(75, 68, 56, 255))
        p = max(0.03, min(1.0, float(progress or 0.08)))
        kx = int(px1 + (px2 - px1) * p)
        d.rounded_rectangle([px1, py, kx, py + 7], radius=4, fill=(246, 186, 68, 255))
        d.ellipse([kx - 9, py - 5, kx + 9, py + 12], fill=(255, 224, 140, 255))

        d.text((130, 616), pos_str or "00:00", font=f_time, fill=(224, 212, 188, 255))
        dw = _text_w(d, duration_str or "--:--", f_time)
        d.text((1150 - dw, 616), duration_str or "--:--", font=f_time, fill=(224, 212, 188, 255))

        # Center playback glyph accent
        d.ellipse([620, 612, 660, 652], fill=(238, 176, 62, 255))
        d.rectangle([632, 623, 637, 641], fill=(18, 14, 10, 255))
        d.rectangle([643, 623, 648, 641], fill=(18, 14, 10, 255))
        d.polygon([(588, 622), (574, 632), (588, 642)], fill=(238, 176, 62, 230))
        d.rectangle([570, 622, 574, 642], fill=(238, 176, 62, 230))
        d.polygon([(692, 622), (706, 632), (692, 642)], fill=(238, 176, 62, 230))
        d.rectangle([706, 622, 710, 642], fill=(238, 176, 62, 230))

        canvas.convert("RGB").save(out_path, "JPEG", quality=90)
        return out_path
    except Exception as e:
        print(f"[thumb render warn] {e}")
        return None


def render_welcome_card(out_path: str, user_name: str, user_img_path: str = ""):
    if not _HAS_PIL:
        return None
    try:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        canvas = _make_studio_bg(1280, 720)
        d = ImageDraw.Draw(canvas)

        u_img = None
        if user_img_path and os.path.exists(user_img_path):
            try:
                u_img = Image.open(user_img_path)
            except Exception:
                u_img = None
        if u_img is None:
            u_img = _draw_vinyl_icon(360)
        _paste_gold_circle(canvas, u_img, 640, 250, 148)

        f_big = _load_font(54, True)
        f_sub = _load_font(28, True)
        f_tag = _load_font(22, False)

        t1 = "SARKAR MUSIC"
        w1 = _text_w(d, t1, f_big)
        d.text((640 - w1 // 2, 430), t1, font=f_big, fill=(248, 200, 96, 255))

        t2 = _fit_text(d, f"Welcome, {_safe_pil_text(user_name, 'Sarkar')}", f_sub, 920)
        w2 = _text_w(d, t2, f_sub)
        d.text((640 - w2 // 2, 505), t2, font=f_sub, fill=(255, 250, 240, 255))

        t3 = "Private VC Soundboard  •  YouTube Player  •  Autoplay"
        w3 = _text_w(d, t3, f_tag)
        d.text((640 - w3 // 2, 558), t3, font=f_tag, fill=(214, 180, 110, 240))

        # Symmetric golden bars
        rng = random.Random("sarkar_welcome")
        for i in range(18):
            bh = rng.randint(10, 38)
            d.rounded_rectangle([390 + i * 28, 635 - bh, 400 + i * 28, 635], radius=4, fill=(238, 176, 62, 195))

        canvas.convert("RGB").save(out_path, "JPEG", quality=90)
        return out_path
    except Exception as e:
        print(f"[welcome thumb warn] {e}")
        return None
