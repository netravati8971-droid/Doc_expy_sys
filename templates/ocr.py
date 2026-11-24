
import os
import pytesseract
import pymupdf
from PIL import Image


# Tesseract OCR installation path
pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)


# Supported file formats
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}


def extract_text(file_path):

    # Check whether file exists
    if not os.path.isfile(file_path):
        raise FileNotFoundError("Document file not found.")

    # Get file extension
    extension = os.path.splitext(file_path)[1].lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file format.")

    try:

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

                    # Convert PDF page into image
                    pix = page.get_pixmap(
                        matrix=pymupdf.Matrix(2, 2),
                        alpha=False
                    )

                    image = Image.frombytes(
                        "RGB",
                        [pix.width, pix.height],
                        pix.samples
                    )

                    # Extract text using Tesseract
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
