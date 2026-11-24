
import pymupdf

doc = pymupdf.open()
page = doc.new_page()

text = """
SAMPLE DOCUMENT

Document Type: Driving Licence
Holder Name: Test User
Document Number: DL123456

Issue Date: 10/01/2024
Expiry Date: 10/01/2034
"""

page.insert_text((70, 100), text, fontsize=16)

doc.save("sample.pdf")
doc.close()

print("Sample PDF created successfully!")
