
import os
import shutil
import pytesseract
import pymupdf
from PIL import Image, UnidentifiedImageError


# -----------------------------------------
# TESSERACT CONFIGURATION
# -----------------------------------------

if os.name == "nt":
    pytesseract.pytesseract.tesseract_cmd = (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    )
else:
    tesseract_path = shutil.which("tesseract")

    if not tesseract_path:
        raise RuntimeError(
            "Tesseract OCR is not installed on the server."
        )

    pytesseract.pytesseract.tesseract_cmd = tesseract_path


# -----------------------------------------
# OCR TEXT EXTRACTION FUNCTION
# -----------------------------------------

def extract_text(file_path):

    # Check whether file exists
    if not os.path.isfile(file_path):
        return "Error: Document file not found."

    extension = os.path.splitext(file_path)[1].lower()

    try:

        # Check Tesseract installation
        pytesseract.get_tesseract_version()

        # ---------------------------------
        # IMAGE DOCUMENTS
        # ---------------------------------

        if extension in [".png", ".jpg", ".jpeg", ".tiff", ".bmp"]:

            with Image.open(file_path) as image:

                image = image.convert("RGB")

                extracted_text = pytesseract.image_to_string(
                    image,
                    config="--psm 3"
                )

                return extracted_text.strip() or "No text found in the image."

        # ---------------------------------
        # PDF DOCUMENTS
        # ---------------------------------

        elif extension == ".pdf":

            extracted_text = []

            with pymupdf.open(file_path) as pdf:

                if len(pdf) == 0:
                    return "Error: PDF document is empty."

                # Process maximum 5 pages
                for page_number in range(min(len(pdf), 5)):

                    page = pdf.load_page(page_number)

                    direct_text = page.get_text().strip()
                    if direct_text:
                        extracted_text.append(direct_text)
                        continue

                    # Convert scanned PDF page into image for Tesseract OCR
                    pix = page.get_pixmap(
                        matrix=pymupdf.Matrix(2, 2),
                        colorspace=pymupdf.csRGB,
                        alpha=False
                    )

                    image = Image.frombytes(
                        "RGB",
                        (pix.width, pix.height),
                        pix.samples
                    )

                    # Extract text using Tesseract
                    text = pytesseract.image_to_string(
                        image,
                        config="--psm 3"
                    )

                    if text.strip():
                        extracted_text.append(text.strip())

            if extracted_text:
                return "\n\n".join(extracted_text)

            return "No text found in the PDF document."

        # ---------------------------------
        # UNSUPPORTED FILE FORMAT
        # ---------------------------------

        else:
            return "Unsupported file format. Please upload PDF, PNG, JPG, JPEG, TIFF or BMP."

    # -------------------------------------
    # ERROR HANDLING
    # -------------------------------------

    except pytesseract.TesseractNotFoundError:
        return "OCR Error: Tesseract OCR is not installed or configured correctly."

    except pymupdf.FileDataError:
        return "OCR Error: Invalid or corrupted PDF document."

    except (UnidentifiedImageError, OSError):
        return "OCR Error: Unable to read the uploaded document."

    except Exception as error:
        return f"OCR Error: {str(error)}"
