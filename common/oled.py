"""0.96인치 OLED (SSD1306, 128×64, I²C). 공동현관 안내 문구를 몇 줄 띄운다.

추가 라이브러리 없이 PIL(글자 그리기)과 smbus(I²C)만 쓴다. Pi에서:
    sudo raspi-config nonint do_i2c 0          # I²C 켜기 (한 번)
    sudo apt install -y python3-smbus i2c-tools fonts-noto-cjk
    i2cdetect -y 1                             # 3c가 보이면 연결된 것

화면이 왼쪽으로 2칸쯤 밀려 보이면 SH1106 칩(1.3인치)이라 COLUMN_OFFSET = 2.
"""
import threading

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 128, 64
FONT_PATHS = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]
INIT = [0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40, 0x8D, 0x14, 0x20, 0x02,
        0xA1, 0xC8, 0xDA, 0x12, 0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF]


def load_font(size: int):
    for path in FONT_PATHS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()   # 한글이 없는 글꼴: fonts-noto-cjk를 설치한다


def wrap(text: str, font, width: int = WIDTH) -> list:
    """글자 단위로 줄을 나눈다 (한글은 띄어쓰기가 적어서 글자 단위가 낫다)."""
    lines, line = [], ""
    for ch in text:
        if ch == "\n" or (line and font.getlength(line + ch) > width):
            lines.append(line)
            line = "" if ch in "\n " else ch
        else:
            line += ch
    if line:
        lines.append(line)
    return lines


def render(title: str, body: str = "", title_size: int = 16, body_size: int = 12) -> Image.Image:
    """첫 줄은 크게, 나머지는 작게. 넘치는 줄은 '…'로 끝낸다."""
    image = Image.new("1", (WIDTH, HEIGHT), 0)
    draw = ImageDraw.Draw(image)
    big, small = load_font(title_size), load_font(body_size)
    y = 0
    rows = [(line, big, title_size + 2) for line in wrap(title, big)[:2]]
    rows += [(line, small, body_size + 2) for line in wrap(body, small)]
    for i, (line, font, height) in enumerate(rows):
        if y + height > HEIGHT:
            break
        last = i + 1 < len(rows) and y + height + rows[i + 1][2] > HEIGHT
        if last:
            while line and font.getlength(line + "…") > WIDTH:
                line = line[:-1]
            line += "…"
        draw.text((0, y - 2), line, font=font, fill=1)
        y += height
    return image


def to_pages(image: Image.Image) -> bytes:
    """SSD1306 메모리 모양으로: 8줄 묶음(페이지) × 128칸, 한 바이트의 아래 비트가 위쪽 점."""
    px = image.convert("1").load()
    out = bytearray()
    for page in range(HEIGHT // 8):
        for x in range(WIDTH):
            byte = 0
            for bit in range(8):
                if px[x, page * 8 + bit]:
                    byte |= 1 << bit
            out.append(byte)
    return bytes(out)


class Oled:
    COLUMN_OFFSET = 0

    def __init__(self, bus: int = 1, address: int = 0x3C, column_offset: int = 0):
        try:
            from smbus2 import SMBus
        except ImportError:
            from smbus import SMBus
        self.bus = SMBus(bus)
        self.address = address
        self.column_offset = column_offset
        self._lock = threading.Lock()
        self._command(INIT)
        self.clear()

    def _command(self, values) -> None:
        for i in range(0, len(values), 16):
            self.bus.write_i2c_block_data(self.address, 0x00, list(values[i:i + 16]))

    def draw(self, image: Image.Image) -> None:
        data = to_pages(image)
        with self._lock:
            for page in range(HEIGHT // 8):   # 페이지마다 위치를 정하고 128바이트 (SH1106도 이 방식이면 된다)
                col = self.column_offset
                self._command([0xB0 + page, 0x00 | (col & 0x0F), 0x10 | (col >> 4)])
                row = data[page * WIDTH:(page + 1) * WIDTH]
                for i in range(0, WIDTH, 32):
                    self.bus.write_i2c_block_data(self.address, 0x40, list(row[i:i + 32]))

    def show(self, title: str, body: str = "") -> None:
        self.draw(render(title, body))

    def clear(self) -> None:
        self.draw(Image.new("1", (WIDTH, HEIGHT), 0))

    def close(self) -> None:
        try:
            self.clear()
            self._command([0xAE])
        finally:
            self.bus.close()
