"""Encode existing ticket codes locally; no external QR service."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / 'vendor'))
import qrcode
from qrcode.image.svg import SvgPathFillImage

def make_ticket_qr(code):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=4)
    qr.add_data(code)
    qr.make(fit=True)
    return qr.make_image(image_factory=SvgPathFillImage).to_string()
