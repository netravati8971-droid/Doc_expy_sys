
import os
import shutil
import pytesseract
import pymupdf
from PIL import Image


# --------------------------------
# AUTOMATIC TESSERACT CONFIGURATION
# --------------------------------

def configure_tesseract():

    # Use explicitly configured path if provided
    custom_path = os.environ.get("TESSERACT_CMD")

    if custom_path:
        pytesseract.pytesseract.tesseract_cmd = custom_path
        return

    # Automatically detect Tesseract from system PATH
    detected_path = shutil.which("tesseract")

    if detected_path:
        pytesseract.pytesseract.tesseract_cmd = detected_path
        return

    # Default Windows installation locations
    if os.name == "nt":

        possible_paths = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"
        ]

        for path in possible_paths:
            if os.path.isfile(path):
                pytesseract.pytesseract.tesseract_cmd = path
                return

    # Linux/macOS: use default executable name
    pytesseract.pytesseract.tesseract_cmd = "tesseract"


configure_tesseract()


# --------------------------------
# SUPPORTED FILE FORMATS
# --------------------------------

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg"
}


# --------------------------------
# EXTRACT TEXT FUNCTION
# --------------------------------

def extract_text(file_path):

    if not os.path.isfile(file_path):
        raise FileNotFoundError("Document file not found.")

    extension = os.path.splitext(file_path)[1].lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file format.")

    try:

        # Check Tesseract availability
        try:
            pytesseract.get_tesseract_version()
        except Exception as error:
            raise RuntimeError(
                "Tesseract OCR is not installed or configured. "
                "Please install Tesseract OCR on the server."
            ) from error

        # --------------------------------
        # IMAGE OCR
        # --------------------------------

        if extension in [".png", ".jpg", ".jpeg"]:

            with Image.open(file_path) as image:

                image = image.convert("RGB")

                extracted_text = pytesseract.image_to_string(
                    image,
                    lang="eng"
                )

                return extracted_text.strip()

        # --------------------------------
        # PDF OCR
        # --------------------------------

        elif extension == ".pdf":

            extracted_text = []

            with pymupdf.open(file_path) as pdf:

                if len(pdf) == 0:
                    raise ValueError("PDF contains no pages.")

                # Scan maximum 5 pages
                for page_number in range(min(len(pdf), 5)):

                    page = pdf.load_page(page_number)

                    pix = page.get_pixmap(
                        matrix=pymupdf.Matrix(2, 2),
                        alpha=False
                    )

                    image = Image.frombytes(
                        "RGB",
                        (pix.width, pix.height),
                        pix.samples
                    )

                    page_text = pytesseract.image_to_string(
                        image,
                        lang="eng"
                    )

                    extracted_text.append(page_text.strip())

            return "\n\n".join(extracted_text)

    except Exception as error:

        raise RuntimeError(
            f"OCR scanning failed: {error}"
        ) from error
