"""嵌进固件的网页（配网页）：去缩进、整行注释、空行后 gzip（mtime=0，内容不变输出就不变）。

用法：python gz_page.py 源.html 输出.gz
页面里不用模板字符串、<pre>，所以行首空白可以放心去掉；行尾注释不动（可能在字符串里）。
"""
import gzip
import re
import sys


def minify(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)       # CSS 注释（JS 里不用块注释）
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        out.append(s)
    return "\n".join(out) + "\n"


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    with open(src, encoding="utf-8") as f:
        data = minify(f.read()).encode("utf-8")
    with open(dst, "wb") as f:
        f.write(gzip.compress(data, 9, mtime=0))


if __name__ == "__main__":
    main()
