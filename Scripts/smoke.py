"""Exercise both text and dynamic vision via the running local proxy."""
import base64
import io
import json
import secrets
import time
from urllib.request import Request, urlopen
from PIL import Image, ImageDraw, ImageFont
from ple8_thinking import VISION_TUNED

def ask(content, target):
    body = dict(model=VISION_TUNED, messages=[dict(role="user", content=content)],
                stream=False, max_tokens=2048)
    req = Request("http://127.0.0.1:18747/v1/chat/completions",
                  json.dumps(body).encode(), {"Content-Type": "application/json"})
    start = time.monotonic()
    with urlopen(req, timeout=600) as result:
        reply = json.load(result)
    answer = reply["choices"][0]["message"].get("content") or ""
    print(f"{time.monotonic()-start:.2f}s | expected {target} | got {answer[:200]}")
    if answer.strip() != target:
        raise SystemExit("Check the response and model ID.")

ask("Reply with only the number: 19 + 23", "42")
digits = str(100000 + secrets.randbelow(900000))
image = Image.new("RGB", (640, 240), "white")
ImageDraw.Draw(image).text((320,120), digits, font=ImageFont.load_default(size=110),
                           fill="black", anchor="mm")
buf = io.BytesIO()
image.save(buf, format="PNG")
url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
ask([dict(type="text", text="Read the six digits. Reply with digits only."),
     dict(type="image_url", image_url=dict(url=url))], digits)
print("Text and vision OK")
