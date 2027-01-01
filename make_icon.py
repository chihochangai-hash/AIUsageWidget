from pathlib import Path
from PySide6.QtGui import QGuiApplication
from tray import create_mascot_icon

app = QGuiApplication([])
assets = Path(__file__).resolve().parent / "assets"
assets.mkdir(exist_ok=True)
icon = create_mascot_icon("#22c55e", 256)
pix = icon.pixmap(256, 256)
# Save PNG and convert to multi-size ICO with Pillow
png_path = assets / "app.png"
ico_path = assets / "app.ico"
pix.save(str(png_path), "PNG")

from PIL import Image
im = Image.open(png_path)
im.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("Saved", ico_path)
