# Extract and compare upload request #05 (main?) vs #18 (SKU?)
import zipfile
import re

saz_path = r"c:\Users\li\Desktop\zhuabao\shang.saz"
z = zipfile.ZipFile(saz_path, "r")

def get_request(zipf, n):
    c = zipf.read("raw/%02d_c.txt" % n).decode("utf-8-sig", errors="ignore")
    # First line = request line
    lines = c.split("\n")
    first = lines[0]
    # Find body (after \r\n\r\n or \n\n)
    body = ""
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "" and i + 1 < len(lines):
            body = "\n".join(lines[i+1:])
            break
    return first, c[:2500], body[:8000]  # headers + body start

for num in [5, 18]:
    first, headers, body = get_request(z, num)
    print("=" * 60)
    print("REQUEST #%02d" % num)
    print("Request line:", first[:200])
    print()
    print("--- URL query (if any) ---")
    if "?" in first:
        q = first.split("?", 1)[1].split(" ", 1)[0]
        print(q)
    print()
    print("--- Form field names (multipart) ---")
    for m in re.finditer(r'name="([^"]+)"', body):
        print("  ", m.group(1))
    print()
    print("--- (body omitted, see upload_compare.txt)")
    print()

z.close()

# Also write to file to avoid console encoding (reopen zip: z already closed)
with open(r"c:\Users\li\Desktop\zhuabao\upload_compare.txt", "w", encoding="utf-8") as f:
    z2 = zipfile.ZipFile(saz_path, "r")
    for num in [5, 18]:
        first, headers, body = get_request(z2, num)
        f.write("=== REQUEST #%02d ===\n" % num)
        f.write("URL: " + first.split(" ")[1] + "\n")
        names = re.findall(r'name="([^"]+)"', body)
        f.write("Form names: " + ", ".join(names) + "\n")
        # Only safe chars for body
        f.write("Body snippet (ascii): " + body[:2000].encode("ascii", errors="replace").decode() + "\n\n")
    z2.close()
print("Wrote upload_compare.txt")
