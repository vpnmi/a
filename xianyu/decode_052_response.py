# 解压 so1.saz 中 052 会话的 zstd 响应体，并查找 offerList
import zstandard as zstd

path = r"C:\Users\li\Desktop\zhuabao\so1_saz_extract\raw\052_s.txt"
with open(path, "rb") as f:
    raw = f.read()

# 找响应体起始（\r\n\r\n 或 \n\n）
idx = raw.find(b"\r\n\r\n")
if idx < 0:
    idx = raw.find(b"\n\n")
if idx < 0:
    print("No header end")
    exit(1)
body = raw[idx + 4:]
dctx = zstd.ZstdDecompressor()
# 响应头 Content-Length: 48391 为压缩后长度，解压后更大
decoded = dctx.decompress(body, max_output_size=10*1024*1024)
text = decoded.decode("utf-8", errors="replace")
# 前 6000 字符 + 是否含 offerList
print("=== 前 6000 字符 ===")
print(text[:6000])
print("\n=== 含 'offerList' 次数 ===")
print(text.count("offerList"))
print("\n=== 含 'offerId' 次数 ===")
print(text.count("offerId"))
