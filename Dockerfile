
FROM python:3.12-slim

# Install Tesseract OCR and English language data
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Copy project files
COPY . .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Set Python environment
ENV PYTHONUNBUFFERED=1

# Start Flask application
CMD ["gunicorn", "app:app", "--bind", "0.0.0.0:10000"]
