
import os
import shutil
import pytesseract
import pymupdf
from PIL import Image

if os.name == "nt":
    pytesseract.pytesseract.tesseract_cmd = (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    )
else:
    pytesseract.pytesseract.tesseract_cmd = (
        shutil.which("tesseract") or "/usr/bin/tesseract"
    )


def extract_text(file_path):

    if not os.path.isfile(file_path):
        raise FileNotFoundError("Document file not found.")

    extension = os.path.splitext(file_path)[1].lower()

    try:
        # Read image files
        if extension in [".png", ".jpg", ".jpeg"]:
            image = Image.open(file_path)
            return pytesseract.image_to_string(image)

        # Read PDF files
        elif extension == ".pdf":
            pdf = pymupdf.open(file_path)
            extracted_text = []

            for page_number in range(min(len(pdf), 5)):
                page = pdf.load_page(page_number)

                pix = page.get_pixmap(
                    matrix=pymupdf.Matrix(2, 2)
                )

                image = Image.frombytes(
                    "RGB",
                    [pix.width, pix.height],
                    pix.samples
                )

                text = pytesseract.image_to_string(image)
                extracted_text.append(text)

            pdf.close()
            return "\n".join(extracted_text)

        else:
            return "Unsupported file format."

    except Exception as error:
        return f"OCR Error: {error}"
