# test_ocr.py —— 临时测试，测完可删
from ocr import get_text

image_path = r"D:\prepare\text.jpg"  # 换成你实际测试图片的路径

lines = get_text(image_path)
print(f"识别行数: {len(lines)}")
for i, line in enumerate(lines, 1):
    print(f"[{i}] {line}")