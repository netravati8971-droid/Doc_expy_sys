
from ocr import extract_text

file_path = input("Enter document file path: ")

result = extract_text(file_path)

print("\n========== EXTRACTED TEXT ==========\n")
print(result)
